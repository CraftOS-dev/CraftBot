import { useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Loader2, RefreshCw, Eye, Wrench, Database, ExternalLink } from 'lucide-react'
import { Button, IconButton } from '../../components/ui'
import { usePersistedState } from '../../hooks'
import { formatNumber } from '../../i18n/format'
import { UI_STATE, type OpenRouterFilters } from '../../store/uiState'
import styles from './SettingsPage.module.css'
import modelStyles from './ModelSettings.module.css'
import {
  SettingsRow,
  SettingsBlock,
  SettingsSelect,
  SettingsInput,
  settingsLayoutStyles as layout,
} from './SettingsLayout'

export interface OpenRouterModel {
  id: string
  canonical_slug: string | null
  name: string
  description: string
  context_length: number | null
  input_modalities: string[]
  output_modalities: string[]
  pricing: {
    prompt: string | null
    completion: string | null
    image: string | null
    input_cache_read: string | null
    input_cache_write: string | null
  }
  supported_parameters: string[]
  is_moderated: boolean | null
}

export interface OpenRouterCredits {
  balance: number | null
  usage: number
  limit: number | null
  label: string | null
  is_free_tier: boolean | null
}

type WsSend = (type: string, data?: Record<string, unknown>) => void
type WsOnMessage = (type: string, handler: (data: unknown) => void) => () => void

// ─────────────────────────────────────────────────────────────────────
// Hooks: catalog and credits
// ─────────────────────────────────────────────────────────────────────

export function useOpenRouterCatalog(
  send: WsSend,
  onMessage: WsOnMessage,
  isConnected: boolean,
  enabled: boolean,
  baseUrl?: string,
) {
  const [models, setModels] = useState<OpenRouterModel[]>([])
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [fetchedAt, setFetchedAt] = useState<number | null>(null)
  const requestedRef = useRef(false)
  const prevBaseUrlRef = useRef(baseUrl)
  const { t } = useTranslation(['settings'])

  useEffect(() => {
    const cleanup = onMessage('openrouter_models_get', (data: unknown) => {
      const d = data as { success: boolean; models?: OpenRouterModel[]; error?: string; fetched_at?: number }
      setLoading(false)
      if (d.success && d.models) {
        setModels(d.models)
        setError(null)
        if (d.fetched_at) setFetchedAt(d.fetched_at)
      } else {
        setError(d.error || t('settings:model.orPicker.loadModelsFailed'))
      }
    })
    return cleanup
  }, [onMessage, t])

  // Fetch once after we go enabled+connected. Re-fetch when baseUrl changes.
  useEffect(() => {
    // Reset the guard when baseUrl changes so the new endpoint is fetched.
    if (prevBaseUrlRef.current !== baseUrl) {
      prevBaseUrlRef.current = baseUrl
      requestedRef.current = false
    }
    if (!isConnected || !enabled || requestedRef.current) return
    requestedRef.current = true
    setLoading(true)
    setError(null)
    send('openrouter_models_get', baseUrl ? { baseUrl } : {})
  }, [isConnected, enabled, baseUrl, send])

  const refresh = () => {
    setLoading(true)
    setError(null)
    send('openrouter_models_get', { ...(baseUrl ? { baseUrl } : {}), forceRefresh: true })
  }

  return { models, loading, error, fetchedAt, refresh }
}

export function useOpenRouterCredits(
  send: WsSend,
  onMessage: WsOnMessage,
  isConnected: boolean,
  hasApiKey: boolean,
) {
  const [credits, setCredits] = useState<OpenRouterCredits | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const { t } = useTranslation(['settings'])

  useEffect(() => {
    const cleanup = onMessage('openrouter_credits_get', (data: unknown) => {
      const d = data as {
        success: boolean
        balance?: number | null
        usage?: number
        limit?: number | null
        label?: string | null
        is_free_tier?: boolean | null
        error?: string
      }
      setLoading(false)
      if (d.success) {
        setCredits({
          balance: d.balance ?? null,
          usage: d.usage ?? 0,
          limit: d.limit ?? null,
          label: d.label ?? null,
          is_free_tier: d.is_free_tier ?? null,
        })
        setError(null)
      } else {
        setCredits(null)
        setError(d.error || t('settings:model.orPicker.loadCreditsFailed'))
      }
    })
    return cleanup
  }, [onMessage, t])

  useEffect(() => {
    if (!isConnected || !hasApiKey) {
      setCredits(null)
      return
    }
    setLoading(true)
    send('openrouter_credits_get')
  }, [isConnected, hasApiKey, send])

  return { credits, loading, error }
}

// ─────────────────────────────────────────────────────────────────────
// Helpers
// ─────────────────────────────────────────────────────────────────────

function formatPricePerMillion(p: string | null | undefined): string | null {
  if (p == null) return null
  const n = parseFloat(p)
  if (isNaN(n)) return null
  if (n === 0) return null
  const perM = n * 1_000_000
  if (perM >= 100) return `$${perM.toFixed(0)}`
  if (perM >= 1) return `$${perM.toFixed(2)}`
  if (perM >= 0.01) return `$${perM.toFixed(3)}`
  return `$${perM.toFixed(4)}`
}

function isFreeModel(m: OpenRouterModel): boolean {
  if (m.id.endsWith(':free')) return true
  const p = parseFloat(m.pricing.prompt || '0')
  const c = parseFloat(m.pricing.completion || '0')
  return (isNaN(p) || p === 0) && (isNaN(c) || c === 0)
}

function supportsVision(m: OpenRouterModel): boolean {
  return m.input_modalities.includes('image')
}

function supportsTools(m: OpenRouterModel): boolean {
  return m.supported_parameters.includes('tools') || m.supported_parameters.includes('tool_choice')
}

function supportsCache(m: OpenRouterModel): boolean {
  return Boolean(m.pricing.input_cache_read)
}

function upstreamOf(id: string): string {
  const slash = id.indexOf('/')
  return slash > 0 ? id.slice(0, slash) : id
}

function formatContext(n: number | null | undefined): string {
  if (n == null) return ''
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(n % 1_000_000 === 0 ? 0 : 1)}M`
  if (n >= 1_000) return `${Math.round(n / 1_000)}K`
  return `${n}`
}

// ─────────────────────────────────────────────────────────────────────
// Credits row
// ─────────────────────────────────────────────────────────────────────

interface CreditsBannerProps {
  send: WsSend
  onMessage: WsOnMessage
  isConnected: boolean
  hasApiKey: boolean
}

const openExternal = (url: string) => window.open(url, '_blank', 'noopener,noreferrer')

/** The OpenRouter balance as a Settings row (label left, balance + Top up right). */
export function OpenRouterCreditsBanner({ send, onMessage, isConnected, hasApiKey }: CreditsBannerProps) {
  const { t } = useTranslation(['settings'])
  const { credits, loading, error } = useOpenRouterCredits(send, onMessage, isConnected, hasApiKey)
  const label = t('settings:model.credits')

  if (!hasApiKey) {
    return (
      <SettingsRow label={label} tip={t('settings:model.orPicker.saveKeyForCredits')}>
        <Button
          variant="secondary"
          icon={<ExternalLink size={14} />}
          onClick={() => openExternal('https://openrouter.ai/keys')}
        >
          {t('settings:model.orPicker.getKey')}
        </Button>
      </SettingsRow>
    )
  }

  if (loading) {
    return (
      <SettingsRow label={label}>
        <span className={`${layout.meta} ${modelStyles.loading}`}>
          <Loader2 size={14} className={styles.spinning} /> {t('settings:model.orPicker.loadingCredits')}
        </span>
      </SettingsRow>
    )
  }

  if (error) {
    return <SettingsRow label={label} warning={t('settings:model.orPicker.creditsError', { error })} />
  }

  if (!credits) return null

  const balanceText = credits.balance != null
    ? t('settings:model.orPicker.balanceRemaining', { amount: formatNumber(credits.balance, { minimumFractionDigits: 2, maximumFractionDigits: 2 }) })
    : t('settings:model.orPicker.payAsYouGo')

  return (
    <SettingsRow label={label}>
      <span className={layout.meta}>
        {balanceText}
        {credits.label ? ` · ${credits.label}` : null}
      </span>
      <Button
        variant="secondary"
        icon={<ExternalLink size={14} />}
        onClick={() => openExternal('https://openrouter.ai/credits')}
      >
        {t('settings:model.orPicker.topUp')}
      </Button>
    </SettingsRow>
  )
}

// ─────────────────────────────────────────────────────────────────────
// Model picker
// ─────────────────────────────────────────────────────────────────────

interface PickerProps {
  models: OpenRouterModel[]
  loading: boolean
  error: string | null
  value: string
  onChange: (v: string) => void
  onRefresh: () => void
  requireVision?: boolean
  label: string
  /** Remembers this picker's search and filters separately, e.g. 'llm' / 'vlm'. */
  stateKey: string
}

type ToggleFilter = Exclude<keyof OpenRouterFilters, 'upstream'>

/** The catalog picker as its own Settings section: the list in a block, the slug field in a row. */
export function OpenRouterModelPicker({
  models,
  loading,
  error,
  value,
  onChange,
  onRefresh,
  requireVision = false,
  label,
  stateKey,
}: PickerProps) {
  const { t } = useTranslation(['settings', 'common'])
  const [search, setSearch] = usePersistedState(UI_STATE.settings.openRouterSearch(stateKey))
  const [filters, setFilters] = usePersistedState(UI_STATE.settings.openRouterFilters(stateKey))
  const { free: filterFree, tools: filterTools, cache: filterCache, upstream } = filters
  // VLM picker keeps the vision filter pinned on
  const filterVision = requireVision || filters.vision
  const toggleFilter = (name: ToggleFilter) => setFilters(prev => ({ ...prev, [name]: !prev[name] }))

  const upstreams = useMemo(() => {
    const set = new Set<string>()
    for (const m of models) set.add(upstreamOf(m.id))
    return Array.from(set).sort()
  }, [models])

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase()
    return models.filter(m => {
      if (filterFree && !isFreeModel(m)) return false
      if (filterVision && !supportsVision(m)) return false
      if (filterTools && !supportsTools(m)) return false
      if (filterCache && !supportsCache(m)) return false
      if (upstream && upstreamOf(m.id) !== upstream) return false
      if (!q) return true
      return (
        m.id.toLowerCase().includes(q) ||
        m.name.toLowerCase().includes(q) ||
        (m.description || '').toLowerCase().includes(q)
      )
    })
  }, [models, search, filterFree, filterVision, filterTools, filterCache, upstream])

  const chip = (active: boolean) => `${modelStyles.orChip} ${active ? modelStyles.orChipActive : ''}`

  return (
    <>
      {/* The model (by its slug) on one row; the catalog to pick from under it. */}
      <SettingsRow label={label}>
        <SettingsInput
          type="text"
          className={modelStyles.mono}
          value={value}
          onChange={(e) => onChange(e.target.value)}
          placeholder="anthropic/claude-sonnet-5.5"
          aria-label={label}
        />
      </SettingsRow>
      <SettingsBlock>
        <div className={modelStyles.orToolbar}>
          <SettingsInput
            wide
            type="text"
            placeholder={t('settings:model.orPicker.searchModels', { count: models.length })}
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            aria-label={label}
          />
          <IconButton
            variant="secondary"
            icon={loading ? <Loader2 size={16} className={styles.spinning} /> : <RefreshCw size={16} />}
            tooltip={t('settings:model.orPicker.refreshCatalog')}
            aria-label={t('settings:model.orPicker.refreshCatalog')}
            onClick={onRefresh}
            disabled={loading}
          />
        </div>

        <div className={modelStyles.orFilters}>
          <button type="button" className={chip(filterFree)} onClick={() => toggleFilter('free')} aria-pressed={filterFree}>
            {t('settings:model.orPicker.freeOnly')}
          </button>
          <button
            type="button"
            className={chip(filterVision)}
            onClick={() => !requireVision && toggleFilter('vision')}
            aria-pressed={filterVision}
            disabled={requireVision}
            title={requireVision ? t('settings:model.orPicker.visionRequired') : undefined}
          >
            {t('settings:model.orPicker.vision')}
          </button>
          <button type="button" className={chip(filterTools)} onClick={() => toggleFilter('tools')} aria-pressed={filterTools}>
            {t('settings:model.orPicker.tools')}
          </button>
          <button type="button" className={chip(filterCache)} onClick={() => toggleFilter('cache')} aria-pressed={filterCache}>
            {t('settings:model.orPicker.caching')}
          </button>
          <span className={modelStyles.orUpstream}>
            <SettingsSelect
              value={upstream}
              onChange={(e) => setFilters(prev => ({ ...prev, upstream: e.target.value }))}
              aria-label={t('settings:model.orPicker.anyUpstream')}
            >
              <option value="">{t('settings:model.orPicker.anyUpstream')}</option>
              {upstreams.map(u => (
                <option key={u} value={u}>{u}</option>
              ))}
            </SettingsSelect>
          </span>
        </div>

        <div className={modelStyles.list}>
          {loading && models.length === 0 && (
            <div className={modelStyles.listStatus}>
              <Loader2 size={14} className={styles.spinning} /> {t('settings:model.orPicker.loadingCatalog')}
            </div>
          )}
          {error && (
            <div className={modelStyles.listError}>
              {error}
              <Button variant="secondary" onClick={onRefresh}>{t('common:actions.retry')}</Button>
            </div>
          )}
          {!loading && !error && filtered.length === 0 && (
            <div className={modelStyles.listStatus}>
              {t('settings:model.orPicker.noModels')}
            </div>
          )}
          {filtered.map(m => {
            const free = isFreeModel(m)
            const promptPrice = formatPricePerMillion(m.pricing.prompt)
            const completionPrice = formatPricePerMillion(m.pricing.completion)
            const ctxStr = formatContext(m.context_length)
            const selected = value === m.id
            return (
              <button
                key={m.id}
                type="button"
                className={`${modelStyles.orRow} ${selected ? modelStyles.orRowSelected : ''}`}
                onClick={() => onChange(m.id)}
              >
                <div className={modelStyles.orRowLeft}>
                  <div className={modelStyles.orRowName}>{m.name}</div>
                  <div className={modelStyles.orRowSlug}>{m.id}</div>
                </div>
                <div className={modelStyles.orRowRight}>
                  <div className={modelStyles.orRowMeta}>
                    {ctxStr && <span>{t('settings:model.orPicker.ctx', { ctx: ctxStr })}</span>}
                    {supportsVision(m) && (
                      <span className={modelStyles.orCap} title={t('settings:model.orPicker.visionCapable')}>
                        <Eye size={12} />
                      </span>
                    )}
                    {supportsTools(m) && (
                      <span className={modelStyles.orCap} title={t('settings:model.orPicker.toolCalling')}>
                        <Wrench size={12} />
                      </span>
                    )}
                    {supportsCache(m) && (
                      <span className={modelStyles.orCap} title={t('settings:model.orPicker.promptCaching')}>
                        <Database size={12} />
                      </span>
                    )}
                  </div>
                  <div className={modelStyles.orRowPrice}>
                    {free ? (
                      <span className={modelStyles.orFree}>{t('settings:model.orPicker.free')}</span>
                    ) : promptPrice && completionPrice ? (
                      <span>{t('settings:model.orPicker.price', { prompt: promptPrice, completion: completionPrice })} <span className={modelStyles.orPriceUnit}>{t('settings:model.orPicker.priceUnit')}</span></span>
                    ) : (
                      <span className={modelStyles.orPriceUnit}>{t('settings:model.orPicker.seeOpenRouter')}</span>
                    )}
                  </div>
                </div>
              </button>
            )
          })}
        </div>
      </SettingsBlock>
    </>
  )
}
