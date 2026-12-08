import { useState, useEffect, useRef } from 'react'
import {
  Check,
  X,
  Loader2,
} from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Button, Badge, ConfirmModal } from '../../components/ui'
import { useToast } from '../../contexts/ToastContext'
import { useConfirmModal, usePersistedState, useServerDraft } from '../../hooks'
import styles from './SettingsPage.module.css'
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
  const [apiKeyExpandedByUser, setApiKeyExpandedByUser] = usePersistedState(UI_STATE.settings.modelApiKeyExpanded)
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
        const models = d.success && d.models ? d.models : []
        setDiscoveredModels(models)
        // If exactly one model is served (vLLM / llama.cpp) or the current
        // selection isn't offered, auto-select the first discovered id so
        // the field reflects what the server actually has.
        if (models.length > 0) {
          setLlmModel(prev => (prev && models.includes(prev) ? prev : models[0]))
        }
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

  // Generic /v1/models discovery: fetch whenever the active provider
  // advertises has_model_discovery (new cloud providers). Ollama keeps its
  // own native path above. Local servers (lmstudio/vllm/llamacpp) are
  // excluded: their model id is always a free-text input, so there is
  // nothing to discover for the field.
  useEffect(() => {
    setDiscoveredModels([])
    if (
      !isConnected ||
      !currentProvider?.has_model_discovery ||
      currentProvider?.local_kind ||
      provider === 'remote'
    ) return
    setDiscoveredLoading(true)
    send('provider_models_get', {
      provider,
      baseUrl: newBaseUrl || baseUrls[provider] || undefined,
      apiKey: newApiKey || undefined,
    })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [provider, isConnected, currentProvider?.has_model_discovery, currentProvider?.local_kind, baseUrls, send])

  // Options for the LLM/VLM dropdowns: Ollama native list, else the
  // live-discovered /v1/models list. We never ship a hardcoded model list —
  // providers we can't enumerate online fall back to a free-text input so the
  // suggestions can't go stale.
  // Local servers (lmstudio/vllm/llamacpp) never get a dropdown: the model
  // id is whatever the user loaded on their server, so it stays a text input.
  const modelOptions: string[] =
    provider === 'remote'
      ? ollamaModels
      : currentProvider?.local_kind
        ? []
        : discoveredModels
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

  // Saved key + Remove. The active model's only credential can't be removed
  // (the backend refuses it too): the agent would be left without a model.
  const renderStoredKey = (keyProvider: string) => {
    const locked = keyProvider === savedProvider && !subscriptionOwnsAuth(keyProvider)
    const providerName = providers.find(p => p.id === keyProvider)?.name || keyProvider
    return (
      <div className={styles.storedKeyRow}>
        <div className={styles.maskedKey}>{apiKeys[keyProvider].masked_key}</div>
        <Button
          variant="secondary"
          size="sm"
          disabled={locked || removingKeyFor !== null}
          title={locked ? t('settings:model.apiKey.removeLocked') : undefined}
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
          {removingKeyFor === keyProvider
            ? <Loader2 size={14} className={styles.spinning} />
            : t('common:actions.remove')}
        </Button>
      </div>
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

  return (
    <div className={styles.settingsSection}>
      <div className={styles.sectionHeader}>
        <h3>{t('settings:model.title')}</h3>
        <p>{t('settings:model.subtitle')}</p>
      </div>

      {isLoading ? (
        <div className={styles.loadingState}>
          <Loader2 size={20} className={styles.spinning} />
          <span>{t('common:status.loading')}</span>
        </div>
      ) : (
        <div className={styles.settingsForm}>
          {/* Provider Selection */}
          <div className={styles.formGroup}>
            <label>{t('settings:model.provider')}</label>
            <select value={provider} onChange={(e) => handleProviderChange(e.target.value)}>
              {providers.map(p => (
                <option key={p.id} value={p.id}>{p.name}</option>
              ))}
            </select>
          </div>

          {/* Model Configuration */}
          {currentProvider && (
            <>
              {currentProvider.supports_catalog ? (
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
              ) : (
                <div className={styles.formGroup}>
                  <label>{t('settings:model.llmModel')}</label>
                  {modelOptions.length > 0 ? (
                    <select
                      value={llmModel}
                      onChange={(e) => setLlmModel(e.target.value)}
                    >
                      {/* keep the saved value visible even if not in the list */}
                      {llmModel && !modelOptions.includes(llmModel) && (
                        <option value={llmModel}>
                          {llmModel}
                        </option>
                      )}
                      {modelOptions.map(m => <option key={m} value={m}>{m}</option>)}
                    </select>
                  ) : (
                    <input
                      type="text"
                      value={llmModel}
                      onChange={(e) => setLlmModel(e.target.value)}
                      placeholder={
                        modelsLoading
                          ? t('settings:model.loadingModels')
                          : currentLlmModel || t('settings:model.enterLlmModel')
                      }
                    />
                  )}
                </div>
              )}

              {/* Download new Ollama model / Install Ollama */}
              {provider === 'remote' && (
                <div className={styles.ollamaDownloadSection}>
                  {/* Ollama not detected — show install flow */}
                  {!ollamaModelsLoading && ollamaAvailable === false && (
                    <div className={styles.ollamaInstallBanner}>
                      {/* idle: prompt to install */}
                      {ollamaInstallPhase === 'idle' && (
                        <>
                          <div className={styles.ollamaInstallText}>
                            <strong>{t('settings:model.ollama.notDetected')}</strong>
                            <span>{t('settings:model.ollama.notDetectedDesc')}</span>
                          </div>
                          <div className={styles.ollamaInstallActions}>
                            <button
                              className={styles.installOllamaBtn}
                              onClick={() => {
                                setOllamaInstallPhase('installing')
                                setOllamaInstallLog([])
                                send('local_llm_install')
                              }}
                            >
                              {t('settings:model.ollama.install')}
                            </button>
                            <button
                              className={styles.retryOllamaBtn}
                              onClick={() => {
                                setOllamaModelsLoading(true)
                                dispatch(setOllamaModels({ models: [], available: false }))
                                send('ollama_models_get', { baseUrl: newBaseUrl || baseUrls['remote'] || undefined })
                              }}
                            >
                              {t('common:actions.retry')}
                            </button>
                          </div>
                        </>
                      )}

                      {/* installing: progress bar + live log */}
                      {ollamaInstallPhase === 'installing' && (() => {
                        const pct = getOllamaInstallPercent(ollamaInstallLog)
                        return (
                          <div className={styles.ollamaInstallProgress}>
                            <div className={styles.ollamaInstallProgressHeader}>
                              <Loader2 size={14} className={styles.spinning} />
                              <strong>{t('settings:model.ollama.installing')}</strong>
                              <span className={styles.ollamaInstallPct}>{pct}%</span>
                            </div>
                            <div className={styles.ollamaInstallProgressBar}>
                              <div className={styles.ollamaInstallProgressFill} style={{ width: `${pct}%` }} />
                            </div>
                            <div className={styles.ollamaInstallLog}>
                              {ollamaInstallLog.length === 0
                                ? <span className={styles.ollamaInstallLogLine}>{t('settings:model.ollama.starting')}</span>
                                : ollamaInstallLog.map((line, i) => (
                                    <span key={i} className={styles.ollamaInstallLogLine}>{line}</span>
                                  ))
                              }
                            </div>
                          </div>
                        )
                      })()}

                      {/* error: show message + back button */}
                      {ollamaInstallPhase === 'error' && (
                        <>
                          <div className={styles.ollamaInstallText}>
                            <strong>{t('settings:model.ollama.installFailed')}</strong>
                            <span>{ollamaInstallError}</span>
                          </div>
                          <button
                            className={styles.retryOllamaBtn}
                            onClick={() => {
                              setOllamaInstallPhase('idle')
                              setOllamaInstallError('')
                            }}
                          >
                            {t('settings:model.ollama.back')}
                          </button>
                        </>
                      )}
                    </div>
                  )}

                  {/* Model download — only shown when Ollama is running */}
                  {ollamaAvailable === true && pullPhase === 'idle' && (
                    <button className={styles.downloadModelBtn} onClick={handleDownloadModelClick}>
                      {t('settings:model.ollama.downloadNew')}
                    </button>
                  )}

                  {pullPhase === 'selecting' && (
                    <div className={styles.pullModelPanel}>
                      <div className={styles.pullPanelHeader}>
                        <span>{t('settings:model.ollama.selectModel')}</span>
                        <button onClick={() => setPullPhase('idle')}>&#x2715;</button>
                      </div>
                      <input
                        className={styles.pullModelSearch}
                        placeholder={t('settings:model.ollama.searchModels')}
                        value={modelSearch}
                        onChange={e => setModelSearch(e.target.value)}
                      />
                      <div className={styles.pullModelList}>
                        {suggestedModels
                          .filter(m =>
                            m.name.toLowerCase().includes(modelSearch.toLowerCase()) ||
                            m.label.toLowerCase().includes(modelSearch.toLowerCase())
                          )
                          .map(m => (
                            <label
                              key={m.name}
                              className={`${styles.pullModelItem} ${selectedPullModel === m.name ? styles.pullModelItemSelected : ''}`}
                            >
                              <input
                                type="radio"
                                checked={selectedPullModel === m.name}
                                onChange={() => setSelectedPullModel(m.name)}
                              />
                              <span className={styles.pullModelName}>{m.label}</span>
                              <span className={styles.pullModelSize}>{m.size}</span>
                              {m.recommended && <span className={styles.pullModelBadge}>{t('settings:model.ollama.recommended')}</span>}
                            </label>
                          ))}
                      </div>
                      <div className={styles.pullPanelFooter}>
                        <button
                          className={styles.pullStartBtn}
                          onClick={handleStartPull}
                          disabled={!selectedPullModel}
                        >
                          {t('settings:model.ollama.download')}
                        </button>
                      </div>
                    </div>
                  )}

                  {pullPhase === 'pulling' && (
                    <div className={styles.pullProgressPanel}>
                      <span>{t('settings:model.ollama.downloading', { model: selectedPullModel })}</span>
                      {pullBytes && pullBytes.total > 0 ? (
                        <>
                          <div className={styles.pullProgressBar}>
                            <div className={styles.pullProgressFill} style={{ width: `${pullBytes.percent}%` }} />
                          </div>
                          <div className={styles.pullProgressInfo}>
                            <span>{fmtBytes(pullBytes.completed)} / {fmtBytes(pullBytes.total)}</span>
                            <span>{pullBytes.percent}%</span>
                          </div>
                        </>
                      ) : (
                        <div className={styles.pullProgressBar}>
                          <div className={styles.pullProgressFill} style={{ width: '0%' }} />
                        </div>
                      )}
                      <p className={styles.pullStatusText}>{pullStatus || t('settings:model.ollama.startingShort')}</p>
                    </div>
                  )}
                </div>
              )}

              {currentProvider.has_vlm && (
                currentProvider.supports_catalog ? (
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
                ) : (
                <div className={styles.formGroup}>
                  <label>{t('settings:model.vlmModel')}</label>
                  {(() => {
                    // Ollama filters its list to vision-tagged names; other
                    // providers expose opaque ids, so offer the full
                    // discovered/curated list (the profile's vlm_model
                    // default is pre-selected).
                    const visionKeywords = ['llava', 'vision', 'moondream', 'bakllava', 'vl']
                    const vlmOptions = provider === 'remote'
                      ? (() => {
                          const vm = ollamaModels.filter(m =>
                            visionKeywords.some(kw => m.toLowerCase().includes(kw)))
                          return vm.length > 0 ? vm : ollamaModels
                        })()
                      : modelOptions
                    return vlmOptions.length > 0 ? (
                      <select
                        value={vlmModel}
                        onChange={(e) => setVlmModel(e.target.value)}
                      >
                        {vlmModel && !vlmOptions.includes(vlmModel) && (
                          <option value={vlmModel}>
                            {vlmModel}
                          </option>
                        )}
                        {vlmOptions.map(m => <option key={m} value={m}>{m}</option>)}
                      </select>
                    ) : (
                      <input
                        type="text"
                        value={vlmModel}
                        onChange={(e) => setVlmModel(e.target.value)}
                        placeholder={
                          modelsLoading
                            ? t('settings:model.loadingModels')
                            : currentVlmModel || t('settings:model.enterVlmModel')
                        }
                      />
                    )
                  })()}
                </div>
                )
              )}
            </>
          )}

          {/* Auth (Subscription OAuth + API Key) — either method authorizes
              the provider. When the provider supports both, the subscription
              block sits above an "or" divider and the API-key block sits
              below; whichever is configured wins. When only API-key auth is
              available (most providers), the subscription block is skipped
              and the API key section renders as usual. Element vocabulary
              is intentionally the same as the IntegrationsSettings "OAuth
              or Token" pattern: connectFormDivider between choices,
              standard formGroup / formInput / Button elements throughout. */}
          {(() => {
            const supportsSub = !!currentProvider?.supports_subscription_oauth
            const subStatus = subscriptionOauth[provider]
            const isSubConnected = !!subStatus?.connected
            const isSubPending = !!subscriptionPending[provider]
            const pb = subscriptionPasteback[provider]
            const codeValue = pastebackInput[provider] || ''
            const hasStoredKey = !!apiKeys[provider]?.has_key
            const requiresKey = !!currentProvider?.requires_api_key
            // With both a sign-in and a saved key, say which one is used.
            const subscriptionInUse = supportsSub && hasStoredKey && subscriptionOwnsAuth(provider)
            // When the subscription is connected, the API-key block collapses
            // by default under a subtle toggle. The user can still expand it
            // to change / clear a stored key without disconnecting first.
            const apiKeyExpanded =
              apiKeyExpandedByUser[provider] ?? (!isSubConnected || hasStoredKey)

            const subscriptionBlock = supportsSub && (
              <div className={styles.formGroup}>
                {provider === 'anthropic' && (
                  <p className={styles.hint}>{t('settings:model.subscription.claudeProfileNote')}</p>
                )}
                <label>
                  {t('settings:model.subscription.label')}
                  {isSubConnected ? (
                    <Badge variant="success" style={{ marginLeft: 8 }}>{t('common:status.connected')}</Badge>
                  ) : pb?.awaiting ? (
                    <Badge variant="default" style={{ marginLeft: 8 }}>{t('settings:model.subscription.awaitingCode')}</Badge>
                  ) : null}
                  {subscriptionInUse && (
                    <Badge variant="primary" style={{ marginLeft: 8 }}>{t('settings:model.inUse')}</Badge>
                  )}
                </label>

                {isSubConnected ? (
                  <>
                    {(subStatus?.email || subStatus?.plan) && (
                      <span className={styles.subscriptionIdentity}>
                        {[subStatus?.email, subStatus?.plan].filter(Boolean).join(' · ')}
                      </span>
                    )}
                    <div className={styles.subscriptionButtonRow}>
                      <Button
                        variant="secondary"
                        disabled={isSubPending}
                        onClick={() => {
                          dispatch(setSubscriptionPending({ provider, pending: true }))
                          send('model_subscription_disconnect', { provider })
                        }}
                      >
                        {isSubPending ? <Loader2 size={14} className={styles.spinning} /> : t('common:actions.disconnect')}
                      </Button>
                    </div>
                  </>
                ) : pb?.awaiting ? (
                  <>
                    <input
                      type="text"
                      placeholder={t('settings:model.subscription.pastePlaceholder')}
                      value={codeValue}
                      onChange={(e) => setPastebackInput({ ...pastebackInput, [provider]: e.target.value })}
                      disabled={isSubPending}
                    />
                    <div className={styles.subscriptionButtonRow}>
                      <Button
                        variant="primary"
                        disabled={isSubPending || !codeValue.trim()}
                        onClick={() => {
                          dispatch(setSubscriptionPending({ provider, pending: true }))
                          send('model_subscription_complete', {
                            provider,
                            code: codeValue.trim(),
                            attemptId: pb.attemptId,
                          })
                        }}
                      >
                        {isSubPending ? <Loader2 size={14} className={styles.spinning} /> : t('settings:model.subscription.submitCode')}
                      </Button>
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
                      {pb.authUrl && (
                        <a
                          href={pb.authUrl}
                          target="_blank"
                          rel="noreferrer"
                          className={styles.subscriptionInlineLink}
                        >
                          {t('settings:model.subscription.reopenSignIn')}
                        </a>
                      )}
                    </div>
                    {pb.errorMessage && (
                      <div className={styles.formError}>{pb.errorMessage}</div>
                    )}
                  </>
                ) : subStatus?.setup ? (
                  // Claude Code is missing or too old to sign in: offer to set
                  // it up instead of a sign-in that cannot open a browser.
                  <>
                    <p className={styles.hint}>
                      {subStatus.setup.action === 'install'
                        ? t('settings:model.subscription.claudeCodeMissing')
                        : subStatus.setup.version
                          ? t('settings:model.subscription.claudeCodeOutdated', { version: subStatus.setup.version })
                          : t('settings:model.subscription.claudeCodeOutdatedUnknown')}
                    </p>
                    <div className={styles.subscriptionButtonRow}>
                      <Button
                        variant="primary"
                        disabled={isSubPending}
                        onClick={() => {
                          dispatch(setSubscriptionPending({ provider, pending: true }))
                          send('model_subscription_setup', { provider })
                        }}
                      >
                        {subStatus.setup.action === 'install'
                          ? (isSubPending
                            ? <><Loader2 size={14} className={styles.spinning} /> {t('settings:model.subscription.installingClaudeCode')}</>
                            : t('settings:model.subscription.installClaudeCode'))
                          : (isSubPending
                            ? <><Loader2 size={14} className={styles.spinning} /> {t('settings:model.subscription.updatingClaudeCode')}</>
                            : t('settings:model.subscription.updateClaudeCode'))}
                      </Button>
                    </div>
                  </>
                ) : (
                  <div className={styles.subscriptionButtonRow}>
                    <Button
                      variant="primary"
                      disabled={isSubPending}
                      onClick={() => {
                        dispatch(setSubscriptionPending({ provider, pending: true }))
                        // OpenAI's OAuth uses a proper loopback callback
                        // (http://localhost:1455/auth/callback) — the browser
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
                        ? <><Loader2 size={14} className={styles.spinning} /> {t('settings:model.subscription.openingBrowser')}</>
                        : (currentProvider?.subscription_label || t('settings:model.subscription.signInWith', { provider: currentProvider?.name || provider }))}
                    </Button>
                  </div>
                )}
                {!isSubConnected && subStatus?.configured && (
                  <>
                    <p className={styles.hint}>{t('settings:model.subscription.recoveryHint')}</p>
                    <Button
                      variant="secondary"
                      disabled={isSubPending}
                      onClick={() => {
                        dispatch(setSubscriptionPending({ provider, pending: true }))
                        send('model_subscription_disconnect', { provider })
                      }}
                    >
                      {t('common:actions.disconnect')}
                    </Button>
                  </>
                )}
                {subStatus?.error && !subStatus.setup && (
                  <p role="alert" className={styles.hint}>{subStatus.error}</p>
                )}
              </div>
            )

            // Compact "Use API key instead" toggle when subscription owns
            // auth. Clicking expands the full API-key formGroup below the
            // divider, so the user can still add/replace a key without
            // disconnecting the subscription first.
            const apiKeyCollapsedToggle = supportsSub && isSubConnected && !apiKeyExpanded && (
              <button
                type="button"
                className={styles.subscriptionSecondaryLink}
                onClick={() => setApiKeyExpandedByUser({ ...apiKeyExpandedByUser, [provider]: true })}
              >
                {t('settings:model.subscription.useApiKeyInstead')}
              </button>
            )

            const apiKeyBlock = requiresKey && (
              <div className={styles.formGroup}>
                <label>
                  {t('settings:model.apiKey.label')}
                  {subscriptionInUse ? (
                    <Badge variant="default" style={{ marginLeft: 8 }}>{t('settings:model.notInUse')}</Badge>
                  ) : hasStoredKey ? (
                    <Badge variant="success" style={{ marginLeft: 8 }}>{t('settings:model.apiKey.configured')}</Badge>
                  ) : isSubConnected ? (
                    <Badge variant="default" style={{ marginLeft: 8 }}>{t('settings:model.apiKey.optional')}</Badge>
                  ) : (
                    <Badge variant="warning" style={{ marginLeft: 8 }}>{t('settings:model.apiKey.required')}</Badge>
                  )}
                </label>
                {hasStoredKey && renderStoredKey(provider)}
                <input
                  type="password"
                  value={newApiKey}
                  onChange={(e) => { setNewApiKey(e.target.value); setHasChanges(true) }}
                  placeholder={hasStoredKey ? t('settings:model.apiKey.replacePlaceholder') : t('settings:model.apiKey.enterPlaceholder')}
                />
                {currentProvider?.openrouter_proxy && (
                  <p style={{ fontSize: '0.78rem', color: 'var(--text-muted, #888)', marginTop: 6, lineHeight: 1.4 }}>
                    {apiKeys['openrouter']?.has_key
                      ? t('settings:model.apiKey.proxyConfigured')
                      : t('settings:model.apiKey.proxyFallback')}
                  </p>
                )}
              </div>
            )

            // If the provider doesn't support subscription auth, only the
            // API-key block renders — no divider, no wrapper.
            if (!supportsSub) return apiKeyBlock

            return (
              <>
                {subscriptionBlock}
                {requiresKey && (
                  <div className={styles.connectFormDivider}>{t('settings:model.or')}</div>
                )}
                {apiKeyCollapsedToggle}
                {(apiKeyExpanded || !isSubConnected) && apiKeyBlock}
              </>
            )
          })()}

          {/* OpenRouter credits (catalog providers only — OR today) */}
          {currentProvider?.supports_catalog && (
            <OpenRouterCreditsBanner
              send={send}
              onMessage={onMessage}
              isConnected={isConnected}
              hasApiKey={!!apiKeys[provider]?.has_key}
            />
          )}

          {/* AWS Bedrock credentials */}
          {currentProvider?.is_bedrock && (
            <>
              <div className={styles.formGroup}>
                <label>
                  {t('settings:model.bedrock.accessKeyId')}
                  {awsCredentialsStatus?.has_access_key_id ? (
                    <Badge variant="success" style={{ marginLeft: 8 }}>{t('settings:model.apiKey.configured')}</Badge>
                  ) : (
                    <Badge variant="warning" style={{ marginLeft: 8 }}>{t('settings:model.apiKey.optional')}</Badge>
                  )}
                </label>
                {awsCredentialsStatus?.has_access_key_id && (
                  <div className={styles.maskedKey}>{awsCredentialsStatus.masked_access_key_id}</div>
                )}
                <input
                  type="text"
                  value={newAwsAccessKeyId}
                  onChange={(e) => { setNewAwsAccessKeyId(e.target.value); setHasChanges(true) }}
                  placeholder={
                    awsCredentialsStatus?.has_access_key_id
                      ? t('settings:model.bedrock.accessKeyIdReplace')
                      : 'AKIA...'
                  }
                  autoComplete="off"
                />
                <p style={{ fontSize: '0.78rem', color: 'var(--text-muted, #888)', marginTop: 6, lineHeight: 1.4 }}>
                  {t('settings:model.bedrock.accessKeyIdNote')}
                </p>
              </div>

              <div className={styles.formGroup}>
                <label>
                  {t('settings:model.bedrock.secretAccessKey')}
                  {awsCredentialsStatus?.has_secret_access_key && (
                    <Badge variant="success" style={{ marginLeft: 8 }}>{t('settings:model.apiKey.configured')}</Badge>
                  )}
                </label>
                <input
                  type="password"
                  value={newAwsSecretAccessKey}
                  onChange={(e) => { setNewAwsSecretAccessKey(e.target.value); setHasChanges(true) }}
                  placeholder={
                    awsCredentialsStatus?.has_secret_access_key
                      ? t('settings:model.bedrock.secretReplace')
                      : t('settings:model.bedrock.secretEnter')
                  }
                  autoComplete="off"
                />
              </div>

              <div className={styles.formGroup}>
                <label>
                  {t('settings:model.bedrock.sessionToken')} <span style={{ color: 'var(--text-muted, #888)' }}>{t('settings:model.bedrock.optionalSuffix')}</span>
                </label>
                <input
                  type="password"
                  value={newAwsSessionToken}
                  onChange={(e) => { setNewAwsSessionToken(e.target.value); setHasChanges(true) }}
                  placeholder={t('settings:model.bedrock.sessionTokenPlaceholder')}
                  autoComplete="off"
                />
              </div>

              <div className={styles.formGroup}>
                <label>{t('settings:model.bedrock.region')}</label>
                <input
                  type="text"
                  value={newAwsRegion || awsCredentialsStatus?.region || baseUrls['bedrock'] || ''}
                  onChange={(e) => { setNewAwsRegion(e.target.value); setHasChanges(true) }}
                  placeholder="us-east-1"
                />
                <p style={{ fontSize: '0.78rem', color: 'var(--text-muted, #888)', marginTop: 6, lineHeight: 1.4 }}>
                  {t('settings:model.bedrock.regionNote')}
                </p>
              </div>
            </>
          )}

          {/* Base URL — suppressed for bedrock since region lives in the AWS block above */}
          {currentProvider?.base_url_env && provider !== 'bedrock' && (
            <div className={styles.formGroup}>
              <label>{t('settings:model.serverUrl')}</label>
              <input
                type="text"
                value={newBaseUrl || baseUrls[provider] || ''}
                onChange={(e) => { setNewBaseUrl(e.target.value); setHasChanges(true) }}
                placeholder={currentProvider?.default_base_url || t('settings:model.enterBaseUrl')}
              />
            </div>
          )}

          {/* Actions */}
          <div className={styles.sectionFooter} style={{ borderTop: 'none', paddingTop: 0 }}>
            <Button
              variant="secondary"
              onClick={handleTestConnection}
              disabled={
                isTesting || testRequiresKey
              }
              title={
                testRequiresKey
                  ? t('settings:model.actions.testRequiresKey')
                  : ''
              }
            >
              {isTesting ? (
                <>
                  <Loader2 size={14} className={styles.spinning} />
                  {t('settings:model.actions.testing')}
                </>
              ) : (
                t('settings:model.actions.testConnection')
              )}
            </Button>
            <Button
              variant="primary"
              onClick={handleSave}
              disabled={
                isSaving ||
                isTesting ||
                !(hasChanges || providerDraft.isDirty || llmModelDraft.isDirty || vlmModelDraft.isDirty)
              }
            >
              {isSaving ? (
                <>
                  <Loader2 size={14} className={styles.spinning} />
                  {t('common:status.saving')}
                </>
              ) : isTesting && testBeforeSave ? (
                <>
                  <Loader2 size={14} className={styles.spinning} />
                  {t('settings:model.actions.testingConnection')}
                </>
              ) : (
                t('common:actions.save')
              )}
            </Button>
            {(providerDraft.remoteChanged || llmModelDraft.remoteChanged || vlmModelDraft.remoteChanged) && (
              <RemoteChangeHint
                onLoadLatest={() => {
                  providerDraft.acceptRemote()
                  llmModelDraft.acceptRemote()
                  vlmModelDraft.acceptRemote()
                }}
              />
            )}
          </div>

          {/* Image Generation */}
          <hr style={{ border: 'none', borderTop: '1px solid var(--border-primary)', margin: 'var(--space-4) 0' }} />
          <div className={styles.sectionHeader} style={{ marginBottom: 'var(--space-3)' }}>
            <h3>{t('settings:model.imageGen.title')}</h3>
            <p>{t('settings:model.imageGen.subtitle')}</p>
          </div>
          {(() => {
            const imageGenProviders = providers.filter(p => p.has_image_gen)
            const effectiveImgProvider = newImageGenProvider || imageGenProvider
            const imgProviderInfo = imageGenProviders.find(p => p.id === effectiveImgProvider)
            return (
              <div className={styles.settingsForm} style={{ paddingTop: 0 }}>
                <div className={styles.formGroup}>
                  <label>{t('settings:model.provider')}</label>
                  <select
                    value={effectiveImgProvider}
                    onChange={(e) => {
                      const sel = imageGenProviders.find(p => p.id === e.target.value)
                      setNewImageGenProvider(e.target.value)
                      setNewImageGenModel(sel?.image_gen_model || '')
                      setNewImageGenApiKey('')
                      setImageGenHasChanges(true)
                    }}
                  >
                    {imageGenProviders.map(p => (
                      <option key={p.id} value={p.id}>{p.name}</option>
                    ))}
                  </select>
                </div>

                {/* API Key for image gen provider */}
                {imgProviderInfo?.requires_api_key && (
                  <div className={styles.formGroup}>
                    <label>
                      {t('settings:model.apiKey.label')}
                      {apiKeys[effectiveImgProvider]?.has_key ? (
                        <Badge variant="success" style={{ marginLeft: 8 }}>{t('settings:model.apiKey.configured')}</Badge>
                      ) : (
                        <Badge variant="warning" style={{ marginLeft: 8 }}>{t('settings:model.apiKey.required')}</Badge>
                      )}
                    </label>
                    {apiKeys[effectiveImgProvider]?.has_key && renderStoredKey(effectiveImgProvider)}
                    <input
                      type="password"
                      value={newImageGenApiKey}
                      onChange={(e) => { setNewImageGenApiKey(e.target.value); setImageGenHasChanges(true) }}
                      placeholder={apiKeys[effectiveImgProvider]?.has_key ? t('settings:model.apiKey.replacePlaceholder') : t('settings:model.apiKey.enterPlaceholder')}
                    />
                  </div>
                )}

                {/* Model override */}
                <div className={styles.formGroup}>
                  <label>{t('settings:model.modelLabel')}</label>
                  <input
                    type="text"
                    value={newImageGenModel || currentImageGenModel || ''}
                    onChange={(e) => { setNewImageGenModel(e.target.value); setImageGenHasChanges(true) }}
                    placeholder={imgProviderInfo?.image_gen_model || t('settings:model.imageGen.defaultModel')}
                  />
                </div>

                <div className={styles.sectionFooter} style={{ borderTop: 'none', paddingTop: 0 }}>
                  <Button
                    variant="primary"
                    onClick={handleImageGenSave}
                    disabled={isImageGenSaving || !imageGenHasChanges}
                  >
                    {isImageGenSaving ? (
                      <>
                        <Loader2 size={14} className={styles.spinning} />
                        {t('common:status.saving')}
                      </>
                    ) : (
                      t('common:actions.save')
                    )}
                  </Button>
                </div>
              </div>
            )
          })()}

          {/* Video Generation */}
          <hr style={{ border: 'none', borderTop: '1px solid var(--border-primary)', margin: 'var(--space-4) 0' }} />
          <div className={styles.sectionHeader} style={{ marginBottom: 'var(--space-3)' }}>
            <h3>{t('settings:model.videoGen.title')}</h3>
            <p>{t('settings:model.videoGen.subtitle')}</p>
          </div>
          {(() => {
            const videoGenProviders = providers.filter(p => p.has_video_gen)
            const effectiveVidProvider = newVideoGenProvider || videoGenProvider
            const vidProviderInfo = videoGenProviders.find(p => p.id === effectiveVidProvider)
            return (
              <div className={styles.settingsForm} style={{ paddingTop: 0 }}>
                <div className={styles.formGroup}>
                  <label>{t('settings:model.provider')}</label>
                  <select
                    value={effectiveVidProvider}
                    onChange={(e) => {
                      const sel = videoGenProviders.find(p => p.id === e.target.value)
                      setNewVideoGenProvider(e.target.value)
                      setNewVideoGenModel(sel?.video_gen_model || '')
                      setNewVideoGenApiKey('')
                      setVideoGenHasChanges(true)
                    }}
                  >
                    {videoGenProviders.map(p => (
                      <option key={p.id} value={p.id}>{p.name}</option>
                    ))}
                  </select>
                </div>

                {/* API Key for video gen provider */}
                {vidProviderInfo?.requires_api_key && (
                  <div className={styles.formGroup}>
                    <label>
                      {t('settings:model.apiKey.label')}
                      {apiKeys[effectiveVidProvider]?.has_key ? (
                        <Badge variant="success" style={{ marginLeft: 8 }}>{t('settings:model.apiKey.configured')}</Badge>
                      ) : (
                        <Badge variant="warning" style={{ marginLeft: 8 }}>{t('settings:model.apiKey.required')}</Badge>
                      )}
                    </label>
                    {apiKeys[effectiveVidProvider]?.has_key && renderStoredKey(effectiveVidProvider)}
                    <input
                      type="password"
                      value={newVideoGenApiKey}
                      onChange={(e) => { setNewVideoGenApiKey(e.target.value); setVideoGenHasChanges(true) }}
                      placeholder={apiKeys[effectiveVidProvider]?.has_key ? t('settings:model.apiKey.replacePlaceholder') : t('settings:model.apiKey.enterPlaceholder')}
                    />
                  </div>
                )}

                {/* Model override */}
                <div className={styles.formGroup}>
                  <label>{t('settings:model.modelLabel')}</label>
                  <input
                    type="text"
                    value={newVideoGenModel || currentVideoGenModel || ''}
                    onChange={(e) => { setNewVideoGenModel(e.target.value); setVideoGenHasChanges(true) }}
                    placeholder={vidProviderInfo?.video_gen_model || t('settings:model.imageGen.defaultModel')}
                  />
                </div>

                <div className={styles.sectionFooter} style={{ borderTop: 'none', paddingTop: 0 }}>
                  <Button
                    variant="primary"
                    onClick={handleVideoGenSave}
                    disabled={isVideoGenSaving || !videoGenHasChanges}
                  >
                    {isVideoGenSaving ? (
                      <>
                        <Loader2 size={14} className={styles.spinning} />
                        {t('common:status.saving')}
                      </>
                    ) : (
                      t('common:actions.save')
                    )}
                  </Button>
                </div>
              </div>
            )
          })()}

          <hr style={{ border: 'none', borderTop: '1px solid var(--border-primary)', margin: 'var(--space-4) 0' }} />

          {/* Step Reasoning: the setting of the provider chosen above */}
          <div className={styles.toggleGroup}>
            <div className={styles.toggleInfo}>
              <span className={styles.toggleLabel}>{t('settings:model.decisionReasoning.label')}</span>
              <span className={styles.toggleDesc}>
                {t('settings:model.decisionReasoning.desc')}
              </span>
            </div>
            <input
              type="checkbox"
              className={styles.toggle}
              checked={decisionReasoning[provider] ?? false}
              onChange={(e) => {
                dispatch(setDecisionReasoningFor({ provider, enabled: e.target.checked }))
                send('decision_reasoning_set', { provider, enabled: e.target.checked })
              }}
              disabled={!hasLoadedDecisionReasoning || !(provider in decisionReasoning)}
            />
          </div>

          {/* Slow Mode */}
          <div className={styles.toggleGroup}>
            <div className={styles.toggleInfo}>
              <span className={styles.toggleLabel}>{t('settings:model.slowMode.label')}</span>
              <span className={styles.toggleDesc}>
                {t('settings:model.slowMode.desc')}
              </span>
            </div>
            <input
              type="checkbox"
              className={styles.toggle}
              checked={slowModeEnabled}
              onChange={(e) => {
                dispatch(setSlowModeEnabled(e.target.checked))
                send('slow_mode_set', { enabled: e.target.checked })
              }}
              disabled={isLoadingSlowMode}
            />
          </div>
        </div>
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
                    <span style={{ marginTop: 12, fontWeight: 600, color: '#10b981', display: 'block' }}>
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
    </div>
  )
}
