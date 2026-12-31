import React, { useState, useEffect, useCallback } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import {
  AlertTriangle,
  Loader2,
  Plus,
  RotateCcw,
  X,
  Power,
  Wrench,
  HelpCircle,
  ChevronRight,
  ChevronLeft,
} from 'lucide-react'
import { IntegrationIcon } from '../../components/integrations/IntegrationIcon'
import { useTranslation } from 'react-i18next'
import { Button, ConfirmModal, IconButton } from '../../components/ui'
import { useToast } from '../../contexts/ToastContext'
import { useConfirmModal, usePersistedState } from '../../hooks'
import { UI_STATE } from '../../store/uiState'
import { RESOURCES, useResource } from '../../store/resources'
import { formatNumber } from '../../i18n/format'
import styles from './SettingsPage.module.css'
import tabStyles from './IntegrationsSettings.module.css'
import {
  SettingsPanel,
  SettingsSearch,
  SettingsSection,
  SettingsRow,
  SettingsBlock,
  SettingsField,
  SettingsFooter,
  SettingsEmpty,
  SettingsToggle,
  SettingsSelect,
  SettingsInput,
  settingsLayoutStyles as layout,
} from './SettingsLayout'
import { useSettingsWebSocket } from './useSettingsWebSocket'
import { FigmaCanvasSettings } from './FigmaCanvasSettings'
import { ComposioApps } from './ComposioApps'
import { useAppDispatch, useAppSelector } from '../../store/hooks'
import {
  setDisconnected,
  type Integration,
  type ManagedListAccount,
  type ConfigField,
} from '../../store/slices/integrationsSettingsSlice'
import type {
  ManagedAccount,
  StagedAccountEdits,
  AccountChanges,
  IntegrationAccountsAddResult,
  IntegrationApplyAccountChangesResult,
} from './types'

// --- Multi-account staged-edit helpers -------------------

const emptyStaged = (): StagedAccountEdits => ({
  disconnect: [],
  primary: null,
  aliases: {},
  listen: {},
})

const stagedIsEmpty = (s: StagedAccountEdits): boolean =>
  s.disconnect.length === 0 &&
  s.primary === null &&
  Object.keys(s.aliases).length === 0 &&
  Object.keys(s.listen).length === 0
import {
  selectIntegrations,
  selectIntegrationsTotal,
  selectIntegrationsConnected,
  selectIntegrationsHasLoaded,
} from '../../store/selectors/integrationsSettings'

// Schema-driven settings for the Manage modal's main page: one group under
// the "<name> settings" heading, one row per ``ConfigField`` (a textarea gets
// its label with the box under it). Values flush back to the parent via
// ``onChange``; the single Save lives in the modal footer.
const ConfigFields = ({
  integrationId,
  title,
  tip,
  loading,
  schema,
  values,
  onChange,
}: {
  integrationId: string
  title: string
  tip: string
  loading: boolean
  schema: ConfigField[]
  values: Record<string, any>
  onChange: (values: Record<string, any>) => void
}) => {
  const { t } = useTranslation('settings')
  const setField = (key: string, value: any) => {
    onChange({ ...values, [key]: value })
  }

  const renderControl = (field: ConfigField, id: string) => {
    const cur = values[field.key]
    switch (field.type) {
      case 'checkbox':
        return (
          <SettingsToggle
            label={field.label}
            checked={Boolean(cur)}
            onChange={checked => setField(field.key, checked)}
          />
        )

      case 'list': {
        // Comma-separated <input>. The backend coerces "a, b, c" → ["a","b","c"]
        // on save (see service.py:_coerce). Keep the raw string in state while
        // the user types — converting to an array on every keystroke would
        // strip trailing commas and stop the user typing a second item.
        const display = Array.isArray(cur) ? cur.join(', ') : (cur ?? '')
        return (
          <SettingsInput
            id={id}
            type="text"
            aria-label={field.label}
            placeholder={field.placeholder}
            value={display}
            onChange={e => setField(field.key, e.target.value)}
          />
        )
      }

      case 'select':
        return (
          <SettingsSelect
            id={id}
            aria-label={field.label}
            value={cur ?? ''}
            onChange={e => setField(field.key, e.target.value)}
          >
            {(field.options ?? []).map(opt => (
              <option key={opt.value} value={opt.value}>{opt.label}</option>
            ))}
          </SettingsSelect>
        )

      case 'number':
        return (
          <SettingsInput
            id={id}
            type="number"
            aria-label={field.label}
            placeholder={field.placeholder}
            value={cur ?? ''}
            onChange={e => setField(field.key, e.target.value)}
          />
        )

      case 'text':
      default:
        return (
          <SettingsInput
            id={id}
            type="text"
            aria-label={field.label}
            placeholder={field.placeholder}
            value={cur ?? ''}
            onChange={e => setField(field.key, e.target.value)}
          />
        )
    }
  }

  return (
    <SettingsSection title={title} tip={tip}>
      {loading ? (
        <SettingsEmpty>{t('integrations.manage.loadingSettings')}</SettingsEmpty>
      ) : schema.map(field => {
        const id = `cfg-${integrationId}-${field.key}`
        if (field.type === 'textarea') {
          return (
            <SettingsField key={field.key} label={field.label} tip={field.help || undefined}>
              <textarea
                id={id}
                className={layout.textarea}
                aria-label={field.label}
                placeholder={field.placeholder}
                value={values[field.key] ?? ''}
                onChange={e => setField(field.key, e.target.value)}
                rows={4}
              />
            </SettingsField>
          )
        }
        return (
          <SettingsRow key={field.key} label={field.label} tip={field.help || undefined}>
            {renderControl(field, id)}
          </SettingsRow>
        )
      })}
    </SettingsSection>
  )
}

// Account list + per-account detail are rendered inline in the Manage modal
// (see the drill-down pages in IntegrationsSettings' render). Staging helpers
// (stageAlias / stagePrimary / stageListen / stageDisconnect) live on the
// parent and are committed as one ``integration_apply_account_changes``.

// Connect-panel copy for each QR-login integration lives under
// settings:integrations.<namespace>.*; add a namespace (in every locale)
// when adding a QR-login integration.
const QR_COPY_NS = { whatsapp_web: 'whatsapp', wechat: 'wechat', messenger: 'messenger' } as const
type QrCopyNs = (typeof QR_COPY_NS)[keyof typeof QR_COPY_NS]
function qrCopyNs(id: string | null | undefined): QrCopyNs {
  return id && id in QR_COPY_NS ? QR_COPY_NS[id as keyof typeof QR_COPY_NS] : 'whatsapp'
}
// Account requirements the phone would otherwise reveal only after the scan
// (WeChat refuses accounts not registered with a mainland China number).
const QR_ACCOUNT_NOTE: Partial<Record<QrCopyNs, 'settings:integrations.wechat.accountNote'>> = {
  wechat: 'settings:integrations.wechat.accountNote',
}

export function IntegrationsSettings() {
  const { t } = useTranslation(['settings', 'common'])
  const { send, onMessage } = useSettingsWebSocket()
  const { showToast } = useToast()
  const dispatch = useAppDispatch()

  // The slice caches the list; ResourceSync fetches it when unloaded or stale
  // and refetches it whenever integrations change (connect, disconnect,
  // account or config edits from any tab).
  useResource(RESOURCES.integrations)

  // Slice-backed: list state cached across remounts.
  const integrations = useAppSelector(selectIntegrations)
  const totalIntegrations = useAppSelector(selectIntegrationsTotal)
  const connectedCount = useAppSelector(selectIntegrationsConnected)
  const hasLoaded = useAppSelector(selectIntegrationsHasLoaded)
  const isLoading = !hasLoaded

  // Search
  const [searchQuery, setSearchQuery] = usePersistedState(UI_STATE.settings.integrationsSearch)

  // Reload state
  const [isReloading, setIsReloading] = useState(false)
  const isReloadingRef = React.useRef(false)

  // Connect modal state
  const [showConnectModal, setShowConnectModal] = useState(false)
  const [selectedIntegration, setSelectedIntegration] = useState<Integration | null>(null)
  const [credentials, setCredentials] = useState<Record<string, string>>({})
  const [isConnecting, setIsConnecting] = useState(false)
  const [showConnectHelp, setShowConnectHelp] = useState(false)
  // Mirrors ``selectedIntegration`` for the WebSocket handlers below, whose
  // useEffect doesn't re-subscribe when state changes (so a direct read would
  // be stale). Used to auto-open Manage after a successful connect.
  const selectedIntegrationRef = React.useRef<Integration | null>(null)
  useEffect(() => {
    selectedIntegrationRef.current = selectedIntegration
  }, [selectedIntegration])

  // The Composio page (its own list of apps) in place of the integrations.
  // A new Composio sign-in opens it, or starts it over when it is open.
  const [showComposioApps, setShowComposioApps] = useState(false)
  const [composioSignIns, setComposioSignIns] = useState(0)

  // Manage modal state. The modal opens with the integration_info snapshot,
  // then reads the integration from the slice by id, so a refreshed list
  // (another tab, the agent) keeps it current instead of a stale copy.
  const [showManageModal, setShowManageModal] = useState(false)
  const [managingSnapshot, setManagingIntegration] = useState<Integration | null>(null)
  const managingIntegration = React.useMemo(() => {
    if (!managingSnapshot) return null
    const listed = integrations.find(i => i.id === managingSnapshot.id)
    return listed ? { ...managingSnapshot, ...listed } : managingSnapshot
  }, [managingSnapshot, integrations])
  // Mirrors ``managingIntegration`` for the WebSocket handlers (same reason
  // as ``selectedIntegrationRef`` above — the subscription effect doesn't
  // re-run on state changes, so direct reads would be stale).
  const managingIntegrationRef = React.useRef<Integration | null>(null)
  useEffect(() => {
    managingIntegrationRef.current = managingIntegration
  }, [managingIntegration])
  // True only between an explicit user-triggered ``integration_info`` request
  // and its response. ``integration_info`` results NEVER open the Manage
  // modal unless this flag is set — broadcasts must not open modals.
  const manageRequestedRef = React.useRef(false)

  // --- Multi-account state -------------------------------
  // Real account list for the currently-managed integration, from the
  // ``accounts`` field of the ``integration_info`` payload (and refreshed by
  // accounts-mutation result broadcasts). null = integration without
  // multi-account support → legacy accounts UI.
  const [managedAccounts, setManagedAccounts] = useState<ManagedAccount[] | null>(null)
  // Staged (uncommitted) edits, keyed by integration id. Discarded on every
  // modal close path; pruned when identities vanish from refreshed lists.
  const [stagedEdits, setStagedEdits] = useState<Record<string, StagedAccountEdits>>({})
  const [accountsSaving, setAccountsSaving] = useState(false)
  // Integration id with an "Add account" OAuth flow in flight. Deliberately
  // NOT cleared on modal close (the OAuth flow keeps running server-side and
  // can take minutes); cleared only by the matching result broadcast.
  const [addingAccountFor, setAddingAccountFor] = useState<string | null>(null)
  // Outstanding request ids WE sent (requestId → integration id). Results are
  // broadcast to every client; only ids in these maps may trigger UI
  // reactions (toast / spinner clear / staged clear). Foreign results update
  // data silently. No wall-clock timers anywhere: entries live until their
  // result arrives.
  const pendingAddRef = React.useRef<Map<string, string>>(new Map())
  const pendingApplyRef = React.useRef<Map<string, string>>(new Map())

  // Prune staged entries whose identities no longer exist in a refreshed
  // account list. A staged primary whose account vanished resets to null,
  // i.e. falls back to the real primary.
  const pruneStagedFor = useCallback((integrationId: string, accounts: ManagedAccount[]) => {
    setStagedEdits(prev => {
      const cur = prev[integrationId]
      if (!cur) return prev
      const ids = new Set(accounts.map(a => a.identity))
      const next: StagedAccountEdits = {
        disconnect: cur.disconnect.filter(identity => ids.has(identity)),
        primary: cur.primary !== null && ids.has(cur.primary) ? cur.primary : null,
        aliases: Object.fromEntries(
          Object.entries(cur.aliases).filter(([identity]) => ids.has(identity)),
        ),
        listen: Object.fromEntries(
          Object.entries(cur.listen).filter(([identity]) => ids.has(identity)),
        ),
      }
      if (stagedIsEmpty(next)) {
        const { [integrationId]: _gone, ...rest } = prev
        return rest
      }
      return { ...prev, [integrationId]: next }
    })
  }, [])

  // Apply a fresh account list from any source (our result, foreign
  // broadcast). Updates the open modal's data if it shows this integration;
  // never opens anything.
  const refreshManagedAccounts = useCallback((integrationId: string, accounts: ManagedAccount[]) => {
    const current = managingIntegrationRef.current
    if (current && current.id === integrationId) {
      setManagedAccounts(accounts)
    }
    pruneStagedFor(integrationId, accounts)
  }, [pruneStagedFor])

  // Single close path for the Manage modal — every way of closing it (X,
  // overlay click, disconnect flows) goes through here so staged edits are
  // always discarded.
  const closeManageModal = useCallback(() => {
    managingIntegrationRef.current = null
    setShowManageModal(false)
    setManagingIntegration(null)
    setManagedAccounts(null)
    setAccountsSaving(false)
    setStagedEdits({})
    setManagePage('list')
    setSelectedAccountIdentity(null)
    setConfigValues({})
    setConfigBaseline({})
  }, [])

  // Slow operation overlay — shown during long disconnects (WhatsApp Web's
  // bridge teardown can take 20–30 seconds; without this the user has no
  // feedback until the backend confirms). Cleared by integration_disconnect_result.
  const [pendingOp, setPendingOp] = useState<{
    kind: 'disconnect'
    id: string
    label: string
  } | null>(null)

  // Per-integration runtime config — populated from integration_get_config
  // when the Manage modal opens for an integration with has_config === true.
  // ``configValues`` is keyed by config_field.key. The form is fully driven
  // by ``managingIntegration.config_fields`` (the schema from the backend).
  const [configValues, setConfigValues] = useState<Record<string, any>>({})
  // Last saved/loaded config values — the baseline the current form is diffed
  // against to decide whether the footer shows "unsaved changes".
  const [configBaseline, setConfigBaseline] = useState<Record<string, any>>({})
  const [configLoading, setConfigLoading] = useState(false)
  const [configSaving, setConfigSaving] = useState(false)
  const configLoadRequestRef = React.useRef<string | null>(null)
  const configSaveRequestRef = React.useRef<string | null>(null)

  // Manage modal has two pages: the main page (accounts LIST + integration
  // settings) and one account's DETAIL. Reset to 'list' on every open/close.
  const [managePage, setManagePage] = useState<'list' | 'account'>('list')
  const [selectedAccountIdentity, setSelectedAccountIdentity] = useState<string | null>(null)

  // QR login state (whatsapp_web, wechat) — states mirror the backend
  // login flow verbatim: qr_ready → scanned → promoting → connected, plus
  // code_required (the phone shows a number to type here) and timeout/error.
  const [qrImage, setQrImage] = useState<string | null>(null)
  const [qrSessionId, setQrSessionId] = useState<string | null>(null)
  const [qrStatus, setQrStatus] = useState<'idle' | 'loading' | 'qr_ready' | 'signing_in' | 'scanned' | 'promoting' | 'code_required' | 'connected' | 'timeout' | 'error'>('idle')
  const [qrError, setQrError] = useState<string | null>(null)
  // Seconds left in the current QR window (the backend refreshes the code
  // in cycles); updated on every poll result.
  const [qrExpiresIn, setQrExpiresIn] = useState<number | null>(null)
  // The number typed for code_required, and whether the last one was wrong.
  const [qrPin, setQrPin] = useState('')
  const [qrPinRejected, setQrPinRejected] = useState(false)
  // The integration the live QR flow belongs to; results carry its id.
  const qrIntegrationRef = React.useRef<string | null>(null)
  const qrPollRef = React.useRef<ReturnType<typeof setInterval> | null>(null)
  // Copy namespace of the integration whose connect modal is open.
  const qrNs = qrCopyNs(selectedIntegration?.id)

  // Confirm modal
  const { modalProps: confirmModalProps, confirm } = useConfirmModal()

  // User-gesture close path (X button, overlay click): staged edits are
  // real unsent work — closing silently threw them away in the live bug
  // (typed alias lost with no warning). Ask first when dirty. Programmatic
  // closes (disconnect flows, disconnect_result) still use closeManageModal
  // directly: their outcome supersedes any staged edits.
  const requestCloseManage = () => {
    const staged = managingIntegration
      ? stagedEdits[managingIntegration.id]
      : undefined
    const accountsDirty = staged !== undefined && !stagedIsEmpty(staged)
    const settingsDirty =
      JSON.stringify(configValues) !== JSON.stringify(configBaseline)
    if (managingIntegration && (accountsDirty || settingsDirty)) {
      confirm({
        title: t('settings:integrations.discardConfirmTitle'),
        message: t('settings:integrations.discardConfirmMessage', { name: managingIntegration.name }),
        confirmText: t('settings:integrations.discardConfirmButton'),
        cancelText: t('settings:integrations.keepEditing'),
        variant: 'danger',
      }, closeManageModal)
      return
    }
    closeManageModal()
  }

  // Subscribe to side-effect messages (toasts, modal close). The integrations
  // list itself is updated by the slice via the registry.
  useEffect(() => {
    const cleanups = [
      // The slice handles populating the list. Here we only handle the
      // reload-success toast and error reporting.
      onMessage('integration_list', (data: unknown) => {
        const d = data as { success: boolean; error?: string }
        const wasReloading = isReloadingRef.current
        setIsReloading(false)
        isReloadingRef.current = false
        if (d.success) {
          if (wasReloading) {
            showToast('success', t('settings:integrations.toast.reloaded'))
          }
        } else if (d.error) {
          showToast('error', d.error)
        }
      }),
      onMessage('integration_connect_result', (data: unknown) => {
        const d = data as { success: boolean; message?: string; error?: string; id?: string }
        setIsConnecting(false)
        if (d.success) {
          showToast('success', d.message || t('settings:integrations.toast.connected'))
          setShowConnectModal(false)
          setCredentials({})
          const just = selectedIntegrationRef.current
          if (d.id === 'composio' && just?.id === 'composio') {
            setShowComposioApps(true)
            setComposioSignIns(n => n + 1)
          }
          if (just && just.has_config && (just.config_fields?.length ?? 0) > 0) {
            // Deliberate modal open: follow-up to the user's own connect.
            manageRequestedRef.current = true
            send('integration_info', { id: just.id })
          }
        } else {
          showToast('error', d.error || d.message || t('settings:integrations.toast.connectionFailed'))
        }
      }),
      onMessage('integration_disconnect_result', (data: unknown) => {
        const d = data as { success: boolean; message?: string; error?: string; id?: string }
        // Clear the slow-disconnect overlay if this result is for the
        // operation it was tracking.
        setPendingOp(prev => (prev && d.id && prev.id === d.id) ? null : prev)
        if (d.success) {
          showToast('success', d.message || t('settings:integrations.toast.disconnected'))
          // Only a disconnect of the integration on screen closes the modal.
          if (d.id && d.id === managingIntegrationRef.current?.id) closeManageModal()
        } else {
          showToast('error', d.error || t('settings:integrations.toast.disconnectFailed'))
        }
      }),
      onMessage('integration_info', (data: unknown) => {
        const d = data as {
          success: boolean
          integration?: Integration
          // multi-account integrations: real account list (identity,
          // alias, isPrimary, listen). Absent for legacy integrations.
          accounts?: ManagedAccount[]
          error?: string
        }
        if (d.success && d.integration) {
          if (manageRequestedRef.current) {
            // Response to OUR explicit request (Manage click / post-connect
            // follow-up) — the only path that may OPEN the modal.
            manageRequestedRef.current = false
            // Publish the active integration before requesting config: a fast
            // response can arrive before the effect mirrors React state.
            managingIntegrationRef.current = d.integration
            setManagingIntegration(d.integration)
            setShowManageModal(true)
            // Always open on the accounts list (never a stale detail page).
            setManagePage('list')
            setSelectedAccountIdentity(null)
            setManagedAccounts(d.accounts ?? null)
            if (d.accounts) pruneStagedFor(d.integration.id, d.accounts)
            // If this integration has runtime config, kick off a fetch so the
            // Settings page is populated by the time the user opens it.
            if (d.integration.has_config) {
              setConfigLoading(true)
              setConfigValues({})
              setConfigBaseline({})
              const requestId = crypto.randomUUID()
              configLoadRequestRef.current = requestId
              send('integration_get_config', { id: d.integration.id, requestId })
            }
          } else if (managingIntegrationRef.current?.id === d.integration.id) {
            // Unsolicited info for the integration already on screen —
            // refresh the data silently. Never opens the modal. A payload
            // WITHOUT ``accounts`` (transient v2 lookup failure server-side)
            // must not null out the live account list: that would blank the
            // Manage modal mid-edit and hide the user's staged changes.
            // Keep the last good list instead.
            setManagingIntegration(d.integration)
            if (d.accounts) {
              setManagedAccounts(d.accounts)
              pruneStagedFor(d.integration.id, d.accounts)
            }
          }
        } else if (manageRequestedRef.current) {
          manageRequestedRef.current = false
          showToast('error', d.error || t('settings:integrations.toast.infoFailed'))
        }
      }),
      // Result broadcast for "Add account" (real OAuth; can take minutes).
      // Broadcast to EVERY client — only requestIds we sent may drive UI
      // reactions; foreign results refresh data silently.
      onMessage('integration_accounts_add_result', (data: unknown) => {
        const d = data as IntegrationAccountsAddResult
        const mine = Boolean(d.requestId) && pendingAddRef.current.has(d.requestId)
        // Fresh account list benefits everyone, ours or not — but ONLY from
        // success payloads. Failure payloads carry a best-effort list that
        // may be a fabricated empty array; treating it as authoritative
        // would blank the modal and prune (= silently discard) every staged
        // edit, including an alias mid-typing.
        if (d.ok && d.accounts) refreshManagedAccounts(d.id, d.accounts)
        if (!mine) return
        pendingAddRef.current.delete(d.requestId)
        setAddingAccountFor(prev => (prev === d.id ? null : prev))
        if (d.ok) {
          showToast('success', d.message || t('settings:integrations.toast.accountAdded'))
        } else {
          showToast('error', d.message || t('settings:integrations.toast.accountAddFailed'))
        }
      }),
      // Result broadcast for the batched "Save changes" request.
      onMessage('integration_apply_account_changes_result', (data: unknown) => {
        const d = data as IntegrationApplyAccountChangesResult
        const mine = Boolean(d.requestId) && pendingApplyRef.current.has(d.requestId)
        if (d.ok && d.accounts) {
          if (mine) {
            // OUR save succeeded — clear this integration's staged edits
            // BEFORE rendering the returned list, so no stale overrides
            // shadow the authoritative state.
            setStagedEdits(prev => {
              const { [d.id]: _gone, ...rest } = prev
              return rest
            })
          }
          refreshManagedAccounts(d.id, d.accounts)
        }
        if (!mine) return
        pendingApplyRef.current.delete(d.requestId)
        setAccountsSaving(false)
        if (d.ok) {
          showToast('success', t('settings:integrations.toast.accountChangesSaved'))
        } else {
          // Failure keeps the staged edits (nothing cleared above) so the
          // user can retry; the error is a toast.
          showToast('error', d.error || t('settings:integrations.toast.accountChangesFailed'))
        }
      }),
      // Per-integration runtime config (schema-driven; works for every
      // integration that declares config_class on its handler).
      onMessage('integration_config', (data: unknown) => {
        const d = data as {
          id: string; success: boolean
          requestId?: string
          schema?: ConfigField[]; values?: Record<string, any>
          error?: string
        }
        // Another integration's config must not replace the open form.
        if (d.id !== managingIntegrationRef.current?.id) return
        if (!d.requestId || d.requestId !== configLoadRequestRef.current) return
        configLoadRequestRef.current = null
        setConfigLoading(false)
        if (d.success) {
          const loaded = d.values || {}
          setConfigValues(loaded)
          setConfigBaseline(loaded)
        } else if (d.error) {
          showToast('error', d.error)
        }
      }),
      onMessage('integration_config_updated', (data: unknown) => {
        const d = data as {
          id: string; success: boolean
          requestId?: string
          message?: string; values?: Record<string, any>; error?: string
        }
        if (d.id !== managingIntegrationRef.current?.id) return
        if (!d.requestId || d.requestId !== configSaveRequestRef.current) return
        configSaveRequestRef.current = null
        setConfigSaving(false)
        if (d.success) {
          showToast('success', d.message || t('settings:integrations.toast.settingsSaved'))
          if (d.values) {
            setConfigValues(d.values)
            setConfigBaseline(d.values)
          }
        } else {
          showToast('error', d.error || d.message || t('settings:integrations.toast.settingsFailed'))
        }
      }),
      // QR login handlers (whatsapp_web, wechat). Results carry the
      // integration id; a result for a flow this page is not running is
      // ignored.
      onMessage('integration_qr_result', (data: unknown) => {
        const d = data as { id?: string; success: boolean; session_id?: string; qr_code?: string; status?: string; message?: string; expires_in?: number }
        if (d.id !== qrIntegrationRef.current) return
        if (d.success && d.qr_code) {
          setQrImage(d.qr_code)
          setQrSessionId(d.session_id || null)
          setQrStatus('qr_ready')
          setQrError(null)
          setQrExpiresIn(typeof d.expires_in === 'number' ? d.expires_in : null)
        } else if (d.success && d.status === 'signing_in') {
          // Sign-in window logins (messenger): no code to show, the person
          // signs in in the window that opened on this computer.
          setQrSessionId(d.session_id || null)
          setQrStatus('signing_in')
          setQrError(null)
        } else {
          setQrStatus('error')
          setQrError(d.message || t('settings:integrations.toast.qrFailed'))
        }
      }),
      onMessage('integration_qr_status_result', (data: unknown) => {
        const d = data as { id?: string; success: boolean; status?: string; connected?: boolean; message?: string; qr_code?: string; expires_in?: number; code_rejected?: boolean }
        if (d.id !== qrIntegrationRef.current) return
        const stopPolling = () => {
          if (qrPollRef.current) {
            clearInterval(qrPollRef.current)
            qrPollRef.current = null
          }
        }
        if (d.connected) {
          setQrStatus('connected')
          setShowConnectModal(false)
          showToast('success', d.message || t(`settings:integrations.toast.${qrCopyNs(d.id)}Connected` as const))
          stopPolling()
          setQrImage(null)
          setQrSessionId(null)
          setQrStatus('idle')
          setQrExpiresIn(null)
          const just = selectedIntegrationRef.current
          if (just && just.has_config && (just.config_fields?.length ?? 0) > 0) {
            // Deliberate modal open: follow-up to the user's own connect.
            manageRequestedRef.current = true
            send('integration_info', { id: just.id })
          }
        } else if (d.status === 'qr_ready') {
          // The backend recycles the QR in cycles — always show the newest
          // code and window.
          if (d.qr_code) setQrImage(d.qr_code)
          if (typeof d.expires_in === 'number') setQrExpiresIn(d.expires_in)
          setQrStatus('qr_ready')
        } else if (d.status === 'scanned' || d.status === 'promoting' || d.status === 'signing_in') {
          // Keep polling — completion arrives as `connected`.
          setQrStatus(d.status)
        } else if (d.status === 'code_required') {
          // Keep polling — the typed number moves the flow on.
          setQrStatus('code_required')
          setQrPinRejected(d.code_rejected === true)
        } else if (d.status === 'timeout' || d.status === 'cancelled') {
          setQrStatus('timeout')
          setQrError(d.message || t('settings:integrations.toast.qrExpired'))
          stopPolling()
        } else if (d.status === 'error' || d.status === 'disconnected') {
          setQrStatus('error')
          setQrError(d.message || t('settings:integrations.toast.sessionFailed'))
          stopPolling()
        }
      }),
      onMessage('integration_qr_cancel_result', (data: unknown) => {
        const d = data as { id?: string }
        if (d.id !== qrIntegrationRef.current) return
        setQrImage(null)
        setQrSessionId(null)
        setQrStatus('idle')
        setQrError(null)
      }),
    ]

    return () => cleanups.forEach(c => c())
  }, [send, onMessage, showToast, closeManageModal, pruneStagedFor, refreshManagedAccounts])

  // Poll while a login flow is live (QR pending, scanned, promoting, or
  // waiting for the phone's number).
  useEffect(() => {
    const live = qrStatus === 'qr_ready' || qrStatus === 'signing_in' || qrStatus === 'scanned' || qrStatus === 'promoting' || qrStatus === 'code_required'
    if (live && qrSessionId) {
      startQrPolling(qrSessionId)
    }
    return () => {
      if (qrPollRef.current) {
        clearInterval(qrPollRef.current)
        qrPollRef.current = null
      }
    }
  }, [qrStatus, qrSessionId])

  // Handlers
  const handleReload = () => {
    setIsReloading(true)
    isReloadingRef.current = true
    send('integration_list')
  }

  const handleOpenConnect = (integration: Integration) => {
    setSelectedIntegration(integration)
    setCredentials({})
    setShowConnectHelp(false)
    setShowConnectModal(true)

    if (integration.auth_type === 'interactive' && integration.qr_login) {
      startQr(integration.id)
    }
  }

  // A connect card in the chat links here with the app it is about: its
  // connect window opens, once, when the list has arrived.
  const location = useLocation()
  const navigate = useNavigate()
  const wanted = new URLSearchParams(location.search).get('connect')
  useEffect(() => {
    if (!wanted || !hasLoaded) return
    const target = integrations.find(item => item.id === wanted)
    navigate('/settings?tab=integrations', { replace: true })
    if (target && !target.connected) handleOpenConnect(target)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [wanted, hasLoaded])

  const startQr = (integrationId: string | null) => {
    if (!integrationId) return
    qrIntegrationRef.current = integrationId
    setQrStatus('loading')
    setQrImage(null)
    setQrSessionId(null)
    setQrError(null)
    setQrExpiresIn(null)
    setQrPin('')
    setQrPinRejected(false)
    // force: an explicit user click may always start a flow — the backend
    // guard only blocks non-user-initiated (ghost) starts after a connect.
    send('integration_qr_start', { id: integrationId, force: true })
  }

  const handleRestartQr = () => startQr(qrIntegrationRef.current)

  const startQrPolling = (sessionId: string) => {
    if (qrPollRef.current) {
      clearInterval(qrPollRef.current)
    }
    qrPollRef.current = setInterval(() => {
      send('integration_qr_status', { id: qrIntegrationRef.current, session_id: sessionId })
    }, 2000)
  }

  const handleSubmitQrPin = () => {
    const code = qrPin.trim()
    if (!code || !qrSessionId) return
    send('integration_qr_code', { id: qrIntegrationRef.current, session_id: qrSessionId, code })
    setQrPin('')
    setQrStatus('scanned')
  }

  const handleCancelQr = () => {
    if (qrPollRef.current) {
      clearInterval(qrPollRef.current)
      qrPollRef.current = null
    }
    if (qrSessionId) {
      send('integration_qr_cancel', { id: qrIntegrationRef.current, session_id: qrSessionId })
    }
    setQrImage(null)
    setQrSessionId(null)
    setQrStatus('idle')
    setQrError(null)
    setQrExpiresIn(null)
    setShowConnectModal(false)
  }

  const handleOpenManage = (integration: Integration) => {
    // Explicit user click — the only gesture allowed to open the Manage
    // modal. The flag lets the integration_info handler distinguish this
    // response from unsolicited broadcasts.
    manageRequestedRef.current = true
    send('integration_info', { id: integration.id })
  }

  // --- Multi-account staging + requests ------------------------------------

  // Update one integration's staged edits; drops the entry entirely when it
  // becomes a no-op so "has staged changes" stays accurate.
  const updateStaged = (
    integrationId: string,
    fn: (s: StagedAccountEdits) => StagedAccountEdits,
  ) => {
    setStagedEdits(prev => {
      const next = fn(prev[integrationId] ?? emptyStaged())
      if (stagedIsEmpty(next)) {
        const { [integrationId]: _gone, ...rest } = prev
        return rest
      }
      return { ...prev, [integrationId]: next }
    })
  }

  const stageAlias = (integrationId: string, account: ManagedAccount, value: string) => {
    const alias = value.trim() === '' ? null : value
    updateStaged(integrationId, s => {
      const aliases = { ...s.aliases }
      if (alias === (account.alias ?? null)) {
        delete aliases[account.identity] // back to the real value → no-op
      } else {
        aliases[account.identity] = alias
      }
      return { ...s, aliases }
    })
  }

  const stagePrimary = (integrationId: string, account: ManagedAccount) => {
    const realPrimary = managedAccounts?.find(a => a.isPrimary)?.identity ?? null
    updateStaged(integrationId, s => ({
      ...s,
      // Picking the real primary again = clearing the staged override.
      primary: account.identity === realPrimary ? null : account.identity,
    }))
  }

  const stageListen = (integrationId: string, account: ManagedAccount, value: boolean) => {
    updateStaged(integrationId, s => {
      const listen = { ...s.listen }
      if (value === account.listen) {
        delete listen[account.identity]
      } else {
        listen[account.identity] = value
      }
      return { ...s, listen }
    })
  }

  const stageDisconnect = (integrationId: string, identity: string, marked: boolean) => {
    updateStaged(integrationId, s => ({
      ...s,
      disconnect: marked
        ? (s.disconnect.includes(identity) ? s.disconnect : [...s.disconnect, identity])
        : s.disconnect.filter(i => i !== identity),
    }))
  }

  // "Add account" — immediate real OAuth, no staging. ``send`` goes through
  // the shared SocketClient outbox (queued while disconnected, drained on
  // reconnect), so the request is never dropped behind a connection guard.
  // The spinner is cleared ONLY by the matching result broadcast — OAuth can
  // take minutes and we use no wall-clock timers.
  // Only OAuth-capable integrations ('oauth'/'both') have the backend
  // add-account flow. For everything else — token entry, interactive/QR,
  // token_with_interactive — adding an account IS the regular Connect
  // modal (token connect is additive per identity; whatsapp's QR
  // auto-start lives in handleOpenConnect), so reuse it.
  const handleAddAccount = () => {
    if (!managingIntegration) return
    if (managingIntegration.auth_type !== 'oauth' && managingIntegration.auth_type !== 'both') {
      const target = managingIntegration
      setManagingIntegration(null)
      handleOpenConnect(target)
      return
    }
    const requestId = crypto.randomUUID()
    pendingAddRef.current.set(requestId, managingIntegration.id)
    setAddingAccountFor(managingIntegration.id)
    send('integration_accounts_add', {
      integration_id: managingIntegration.id,
      request_id: requestId,
    })
  }

  // One batched save for all staged edits. Same queued transport as above.
  // Edits referring to accounts that are ALSO marked for disconnect are
  // stripped from the payload: the backend applies disconnects first, so a
  // stale alias/listen/primary entry for a removed identity would make the
  // whole batch fail resolution. (The staged entries themselves are kept
  // until the result arrives, so an Undo before save loses nothing.)
  const handleSaveAccountChanges = () => {
    if (!managingIntegration) return
    const staged = stagedEdits[managingIntegration.id]
    if (!staged || stagedIsEmpty(staged)) return
    const requestId = crypto.randomUUID()
    const removing = new Set(staged.disconnect)
    const changes: AccountChanges = {
      disconnect: staged.disconnect,
      primary:
        staged.primary !== null && removing.has(staged.primary)
          ? null
          : staged.primary,
      aliases: Object.fromEntries(
        Object.entries(staged.aliases).filter(([identity]) => !removing.has(identity)),
      ),
      listen: Object.fromEntries(
        Object.entries(staged.listen).filter(([identity]) => !removing.has(identity)),
      ),
    }
    pendingApplyRef.current.set(requestId, managingIntegration.id)
    setAccountsSaving(true)
    send('integration_apply_account_changes', {
      integration_id: managingIntegration.id,
      request_id: requestId,
      changes,
    })
  }

  const handleConnectToken = () => {
    if (!selectedIntegration) return
    setIsConnecting(true)
    send('integration_connect_token', {
      id: selectedIntegration.id,
      credentials,
    })
  }

  const handleConnectOAuth = () => {
    if (!selectedIntegration) return
    setIsConnecting(true)
    send('integration_connect_oauth', { id: selectedIntegration.id })
  }

  const handleConnectInteractive = () => {
    if (!selectedIntegration) return
    setIsConnecting(true)
    send('integration_connect_interactive', { id: selectedIntegration.id })
  }

  // Slow integrations show a "working…" overlay during disconnect so the
  // user gets visible feedback during the bridge teardown (which can take
  // 20–30 seconds per WhatsApp Web account). Add other slow integrations here.
  const SLOW_DISCONNECT_IDS = new Set(['whatsapp_web'])

  // Disconnect ALL accounts of an integration (list-row Power button).
  // Optimistic: the list flips immediately; the authoritative
  // ``integration_list`` broadcast overwrites it when teardown finishes,
  // and ``integration_disconnect_result`` clears the slow-op overlay.
  const handleDisconnectAll = (integration: Integration) => {
    dispatch(setDisconnected(integration.id))
    if (SLOW_DISCONNECT_IDS.has(integration.id)) {
      setPendingOp({ kind: 'disconnect', id: integration.id, label: integration.name })
    }
    send('integration_disconnect', { id: integration.id })
  }

  const filteredIntegrations = integrations
    .filter(integration => {
      if (!searchQuery) return true
      const query = searchQuery.toLowerCase()
      return integration.name.toLowerCase().includes(query) ||
        integration.description.toLowerCase().includes(query)
    })

  // One row per integration: its logo and name; Manage and Disconnect when
  // connected, Connect when not.
  const integrationRow = (integration: Integration) => (
    <SettingsRow
      key={integration.id}
      label={integration.name}
      icon={<IntegrationIcon id={integration.id} icon={integration.icon} size={20} />}
    >
      {integration.connected ? (
        <>
          {integration.id === 'composio' && (
            <Button variant="secondary" onClick={() => setShowComposioApps(true)}>
              {t('settings:integrations.composio.apps')}
            </Button>
          )}
          <IconButton
            icon={<Wrench size={16} />}
            tooltip={t('settings:integrations.manageAccounts')}
            aria-label={`${t('settings:integrations.manageAccounts')}: ${integration.name}`}
            onClick={() => handleOpenManage(integration)}
          />
          <IconButton
            icon={<Power size={16} />}
            tooltip={t('settings:integrations.disconnectTitle')}
            aria-label={`${t('settings:integrations.disconnectTitle')}: ${integration.name}`}
            onClick={() => {
              confirm({
                title: t('settings:integrations.disconnectConfirmTitle'),
                message: t('settings:integrations.disconnectConfirmMessage', { name: integration.name }),
                confirmText: t('common:actions.disconnect'),
                variant: 'danger',
              }, () => {
                handleDisconnectAll(integration)
              })
            }}
          />
        </>
      ) : (
        <Button
          variant="secondary"
          onClick={() => handleOpenConnect(integration)}
          icon={<Plus size={14} />}
        >
          {t('settings:integrations.connect.connect')}
        </Button>
      )}
    </SettingsRow>
  )

  const spinner = (busy: boolean) => (busy ? <Loader2 size={14} className={styles.spinning} /> : undefined)

  const composio = integrations.find(i => i.id === 'composio')

  return (
    <>
      {showComposioApps && composio?.connected ? (
        <ComposioApps
          key={composioSignIns}
          accounts={composio.accounts as ManagedListAccount[]}
          onBack={() => setShowComposioApps(false)}
          onSignIn={() => handleOpenConnect(composio)}
        />
      ) : (
        <SettingsPanel
          title={t('settings:nav.integrations')}
          count={isLoading ? undefined : `${formatNumber(connectedCount)} / ${formatNumber(totalIntegrations)}`}
          actions={
            <Button
              variant="secondary"
              onClick={handleReload}
              disabled={isReloading}
              icon={<RotateCcw size={14} className={isReloading ? styles.spinning : ''} />}
            >
              {t('settings:integrations.reload')}
            </Button>
          }
        >
          <SettingsSearch
            value={searchQuery}
            onChange={setSearchQuery}
            placeholder={t('settings:integrations.search')}
          />

          {isLoading ? (
            <SettingsSection>
              <SettingsEmpty>{t('settings:integrations.loading')}</SettingsEmpty>
            </SettingsSection>
          ) : filteredIntegrations.length === 0 ? (
            <SettingsSection>
              <SettingsEmpty>
                {searchQuery ? t('settings:integrations.noMatch') : t('settings:integrations.noneAvailable')}
              </SettingsEmpty>
            </SettingsSection>
          ) : (
            <SettingsSection>
              {filteredIntegrations.map(integrationRow)}
            </SettingsSection>
          )}
        </SettingsPanel>
      )}

      {/* Connect Modal */}
      {showConnectModal && selectedIntegration && (() => {
        const credentialRows = selectedIntegration.fields.map(field => (
          <SettingsRow key={field.key} label={field.label}>
            <SettingsInput
              type={field.password ? 'password' : 'text'}
              aria-label={field.label}
              placeholder={field.placeholder}
              value={credentials[field.key] || ''}
              onChange={(e) => setCredentials(prev => ({
                ...prev,
                [field.key]: e.target.value
              }))}
            />
          </SettingsRow>
        ))
        const qrInProgress = qrStatus === 'loading' || qrStatus === 'qr_ready' || qrStatus === 'signing_in'
          || qrStatus === 'scanned' || qrStatus === 'code_required'
        // Composio's browser sign-in leads; its key is the way in for a
        // machine whose browser can't come back to CraftBot.
        const signInFirst = selectedIntegration.auth_type === 'oauth' || selectedIntegration.id === 'composio'
        // The dialog's one action (or the QR flow's Cancel) sits in its footer.
        const connectFooter =
          selectedIntegration.auth_type === 'token' ? (
            <Button
              variant="primary"
              onClick={handleConnectToken}
              disabled={isConnecting}
              icon={spinner(isConnecting)}
            >
              {isConnecting ? t('common:status.connecting') : t('settings:integrations.connect.connect')}
            </Button>
          ) : selectedIntegration.id === 'composio' ? (
            <Button
              variant="secondary"
              onClick={handleConnectToken}
              disabled={isConnecting || !credentials.api_key?.trim()}
            >
              {t('settings:integrations.composio.connectWithKey')}
            </Button>
          ) : selectedIntegration.auth_type === 'both' ? (
            <>
              <Button
                variant="secondary"
                onClick={handleConnectOAuth}
                disabled={isConnecting}
              >
                {t('settings:integrations.connect.useOAuth')}
              </Button>
              <Button
                variant="primary"
                onClick={handleConnectToken}
                disabled={isConnecting}
                icon={spinner(isConnecting)}
              >
                {isConnecting ? t('common:status.connecting') : t('settings:integrations.connect.connectWithToken')}
              </Button>
            </>
          ) : selectedIntegration.auth_type === 'interactive' && selectedIntegration.qr_login && qrInProgress ? (
            <Button variant="secondary" onClick={handleCancelQr}>
              {t('common:actions.cancel')}
            </Button>
          ) : null
        return (
        <div className={styles.modalOverlay} onClick={() => setShowConnectModal(false)}>
          <div className={styles.modalContent} onClick={e => e.stopPropagation()}>
            <div className={styles.modalHeader}>
              <h3>{t('settings:integrations.connect.title', { name: selectedIntegration.name })}</h3>
              <div style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
                {(selectedIntegration.connect_help?.length ?? 0) > 0 && (
                  <button
                    className={styles.modalClose}
                    onClick={() => setShowConnectHelp(v => !v)}
                    title={t('settings:integrations.connect.helpTitle', { name: selectedIntegration.name })}
                    aria-expanded={showConnectHelp}
                  >
                    <HelpCircle size={18} />
                  </button>
                )}
                <button className={styles.modalClose} onClick={() => setShowConnectModal(false)}>
                  <X size={18} />
                </button>
              </div>
            </div>
            <div className={`${styles.modalBody} ${layout.inModal}`}>
              {showConnectHelp && (selectedIntegration.connect_help?.length ?? 0) > 0 && (
                <SettingsSection title={t('settings:integrations.connect.helpTitle', { name: selectedIntegration.name })}>
                  <SettingsBlock>
                    <ol className={tabStyles.steps}>
                      {selectedIntegration.connect_help!.map((step, i) => (
                        <li key={i}>{step}</li>
                      ))}
                    </ol>
                  </SettingsBlock>
                </SettingsSection>
              )}

              {/* OAuth-only integrations, and Composio */}
              {signInFirst && (
                <SettingsSection>
                  <SettingsRow
                    label={selectedIntegration.name}
                    icon={<IntegrationIcon id={selectedIntegration.id} icon={selectedIntegration.icon} size={20} />}
                    tip={t('settings:integrations.connect.oauthDesc', { name: selectedIntegration.name })}
                  >
                    <Button
                      variant="primary"
                      onClick={handleConnectOAuth}
                      disabled={isConnecting}
                      icon={spinner(isConnecting)}
                    >
                      {isConnecting
                        ? t('common:status.connecting')
                        : t('settings:integrations.connect.signInWith', { name: selectedIntegration.name })}
                    </Button>
                  </SettingsRow>
                </SettingsSection>
              )}

              {/* Token-only integrations */}
              {selectedIntegration.auth_type === 'token' && (
                <SettingsSection>{credentialRows}</SettingsSection>
              )}

              {/* Both OAuth and Token integrations */}
              {selectedIntegration.auth_type === 'both' && (
                <SettingsSection title={signInFirst ? t('settings:integrations.composio.orKey') : undefined}>
                  {credentialRows}
                </SettingsSection>
              )}

              {/* Token + Interactive QR integrations (Telegram) */}
              {selectedIntegration.auth_type === 'token_with_interactive' && (
                <>
                  <SettingsSection>
                    {credentialRows}
                    <SettingsFooter>
                      <Button
                        variant="primary"
                        onClick={handleConnectToken}
                        disabled={isConnecting}
                        icon={spinner(isConnecting)}
                      >
                        {isConnecting ? t('common:status.connecting') : t('settings:integrations.connect.connectBot')}
                      </Button>
                    </SettingsFooter>
                  </SettingsSection>
                  <SettingsSection>
                    <SettingsRow
                      label={t('settings:integrations.connect.connectUserQr')}
                      tip={t('settings:integrations.connect.qrDesc')}
                    >
                      <Button
                        variant="secondary"
                        onClick={handleConnectInteractive}
                        disabled={isConnecting}
                        icon={spinner(isConnecting)}
                      >
                        {isConnecting ? t('settings:integrations.connect.waitingQrScan') : t('settings:integrations.connect.connect')}
                      </Button>
                    </SettingsRow>
                  </SettingsSection>
                </>
              )}

              {/* Interactive integrations: generic dispatcher for non-QR logins */}
              {selectedIntegration.auth_type === 'interactive' && !selectedIntegration.qr_login && (
                <SettingsSection>
                  <SettingsRow
                    label={selectedIntegration.name}
                    icon={<IntegrationIcon id={selectedIntegration.id} icon={selectedIntegration.icon} size={20} />}
                    tip={selectedIntegration.description}
                  >
                    <Button
                      variant="primary"
                      onClick={handleConnectInteractive}
                      disabled={isConnecting}
                      icon={spinner(isConnecting)}
                    >
                      {isConnecting
                        ? t('common:status.connecting')
                        : t('settings:integrations.connect.connectNamed', { name: selectedIntegration.name })}
                    </Button>
                  </SettingsRow>
                </SettingsSection>
              )}

              {/* QR login (whatsapp_web, wechat, messenger's sign-in window) */}
              {selectedIntegration.auth_type === 'interactive' && selectedIntegration.qr_login && (
                <>
                  {qrStatus === 'loading' && (
                    <div className={styles.whatsappLoading}>
                      <Loader2 size={32} className={styles.spinning} />
                      <p>{t(`settings:integrations.${qrNs}.starting` as const)}</p>
                    </div>
                  )}

                  {qrStatus === 'qr_ready' && qrImage && (
                    <div className={styles.whatsappQrContainer}>
                      <p className={styles.connectDesc}>
                        {t(`settings:integrations.${qrNs}.scanDesc` as const)}
                      </p>
                      <div className={styles.whatsappQrCode}>
                        <img src={qrImage} alt={t(`settings:integrations.${qrNs}.qrAlt` as const)} />
                      </div>
                      <p className={styles.whatsappQrHint}>
                        {t(`settings:integrations.${qrNs}.linkHint` as const)}
                      </p>
                      {QR_ACCOUNT_NOTE[qrNs] && (
                        <p className={styles.whatsappQrHint}>{t(QR_ACCOUNT_NOTE[qrNs]!)}</p>
                      )}
                      {qrExpiresIn !== null && (
                        <p className={styles.whatsappQrHint}>
                          {qrExpiresIn > 0
                            ? t(`settings:integrations.${qrNs}.refreshIn` as const, { time: `${Math.floor(qrExpiresIn / 60)}:${String(qrExpiresIn % 60).padStart(2, '0')}` })
                            : t(`settings:integrations.${qrNs}.refreshing` as const)}
                        </p>
                      )}
                    </div>
                  )}

                  {qrStatus === 'signing_in' && (
                    <div className={styles.whatsappLoading}>
                      <Loader2 size={32} className={styles.spinning} />
                      <p>{t('settings:integrations.messenger.signInDesc')}</p>
                      <p className={styles.whatsappQrHint}>
                        {t('settings:integrations.messenger.signInHint')}
                      </p>
                    </div>
                  )}

                  {(qrStatus === 'scanned' || qrStatus === 'promoting') && (
                    <div className={styles.whatsappLoading}>
                      <Loader2 size={32} className={styles.spinning} />
                      <p>
                        {qrStatus === 'scanned'
                          ? t(`settings:integrations.${qrNs}.scanned` as const)
                          : t(`settings:integrations.${qrNs}.promoting` as const)}
                      </p>
                    </div>
                  )}

                  {qrStatus === 'code_required' && (
                    <>
                      <p className={styles.connectDesc}>
                        {qrPinRejected
                          ? t('settings:integrations.qrCode.rejected')
                          : t('settings:integrations.qrCode.desc', { name: selectedIntegration.name })}
                      </p>
                      <SettingsSection>
                        <SettingsRow label={t('settings:integrations.qrCode.label')}>
                          <SettingsInput
                            type="text"
                            inputMode="numeric"
                            autoComplete="one-time-code"
                            autoFocus
                            className={tabStyles.code}
                            aria-label={t('settings:integrations.qrCode.label')}
                            value={qrPin}
                            onChange={(e) => setQrPin(e.target.value.replace(/\D/g, ''))}
                            onKeyDown={(e) => { if (e.key === 'Enter') handleSubmitQrPin() }}
                          />
                          <Button variant="primary" onClick={handleSubmitQrPin} disabled={!qrPin}>
                            {t('settings:integrations.qrCode.submit')}
                          </Button>
                        </SettingsRow>
                      </SettingsSection>
                    </>
                  )}

                  {qrStatus === 'timeout' && (
                    <div className={styles.whatsappError}>
                      <AlertTriangle size={24} />
                      <p>{qrError || t(`settings:integrations.${qrNs}.expired` as const)}</p>
                      <Button variant="primary" onClick={handleRestartQr}>
                        {t(`settings:integrations.${qrNs}.startAgain` as const)}
                      </Button>
                    </div>
                  )}

                  {qrStatus === 'error' && (
                    <div className={styles.whatsappError}>
                      <AlertTriangle size={24} />
                      <p>{qrError || t(`settings:integrations.${qrNs}.connectFailed` as const)}</p>
                      <Button variant="primary" onClick={handleRestartQr}>
                        {t(`settings:integrations.${qrNs}.tryAgain` as const)}
                      </Button>
                    </div>
                  )}

                  {qrStatus === 'idle' && (
                    <div className={styles.whatsappIdle}>
                      <p className={styles.connectDesc}>
                        {t(`settings:integrations.${qrNs}.idleDesc` as const)}
                      </p>
                      <Button variant="primary" onClick={() => startQr(selectedIntegration.id)}>
                        {t(`settings:integrations.${qrNs}.generateQr` as const)}
                      </Button>
                    </div>
                  )}

                </>
              )}
            </div>
            {connectFooter && <div className={styles.modalFooter}>{connectFooter}</div>}
          </div>
        </div>
        )
      })()}

      {/* Manage Modal: the accounts list + integration settings live on the
          main page; an account's Edit opens its own detail page. One Save in
          the footer commits everything that's changed. */}
      {showManageModal && managingIntegration && (() => {
        const integration = managingIntegration
        const accounts = managedAccounts ?? []
        const staged = stagedEdits[integration.id]
        const accountsDirty = staged !== undefined && !stagedIsEmpty(staged)
        const settingsDirty =
          JSON.stringify(configValues) !== JSON.stringify(configBaseline)
        const anyDirty = accountsDirty || settingsDirty
        const busy = accountsSaving || configSaving
        const hasConfig =
          integration.has_config && (integration.config_fields?.length ?? 0) > 0
        const adding = addingAccountFor === integration.id

        // Effective primary = staged override falling back to the real one.
        const realPrimary = accounts.find(a => a.isPrimary)?.identity ?? null
        const stagedPrimary =
          staged && staged.primary !== null && !staged.disconnect.includes(staged.primary)
            ? staged.primary
            : null
        const effectivePrimary = stagedPrimary ?? realPrimary

        // Plain-language session labels (only whatsapp_web carries state).
        const stateLabel = (a: ManagedAccount): string => {
          switch (a.sessionState) {
            case 'needs_relink': return t('settings:integrations.manage.state.signedOut')
            case 'reconnecting': return t('settings:integrations.manage.state.reconnecting')
            case 'failed': return t('settings:integrations.manage.state.problem')
            case 'launching': return t('settings:integrations.manage.state.connecting')
            default: return t('settings:integrations.manage.state.connected')
          }
        }
        const isProblem = (a: ManagedAccount): boolean =>
          a.sessionState === 'needs_relink' || a.sessionState === 'failed'
        // Status dot: green = live, amber = transient, red = needs you.
        const dotClass = (a: ManagedAccount): string => {
          if (isProblem(a)) return layout.dotError
          if (a.sessionState === 'reconnecting' || a.sessionState === 'launching') return layout.dotWarn
          return layout.dotOn
        }
        const accountDot = (a: ManagedAccount) => <span className={`${layout.dot} ${dotClass(a)}`} />

        const selectedAccount =
          accounts.find(a => a.identity === selectedAccountIdentity) ?? null
        // Guard: a detail page for an account that vanished falls back to list.
        const page: 'list' | 'account' =
          managePage === 'account' && !selectedAccount ? 'list' : managePage
        const selectedMarked =
          selectedAccount ? (staged?.disconnect.includes(selectedAccount.identity) ?? false) : false

        const goList = () => {
          setManagePage('list')
          setSelectedAccountIdentity(null)
        }
        const relink = () => {
          // QR integrations: the Connect modal starts a fresh link flow;
          // scanning with the same phone replaces the dead session in place.
          setManagingIntegration(null)
          handleOpenConnect(integration)
        }
        const saveAll = () => {
          if (accountsDirty) handleSaveAccountChanges()
          if (settingsDirty) {
            setConfigSaving(true)
            // Preserve fields changed by chat actions or another tab while
            // this form was open; reject concurrent edits to the same field.
            const values = Object.fromEntries(
              Object.entries(configValues).filter(
                ([key, value]) => JSON.stringify(value) !== JSON.stringify(configBaseline[key])
              )
            )
            const expectedValues = Object.fromEntries(
              Object.keys(values).map(key => [key, configBaseline[key]])
            )
            const requestId = crypto.randomUUID()
            configSaveRequestRef.current = requestId
            send('integration_update_config', {
              id: integration.id, values, expected_values: expectedValues, requestId,
            })
          }
        }
        const discardAll = () => {
          setStagedEdits(prev => {
            const { [integration.id]: _gone, ...rest } = prev
            return rest
          })
          setConfigValues(configBaseline)
        }

        return (
        <div className={styles.modalOverlay} onClick={requestCloseManage}>
          <div className={styles.modalContent} onClick={e => e.stopPropagation()}>
            <div className={styles.modalHeader}>
              {page === 'list' ? (
                <div className={styles.mHeaderTitle}>
                  <IntegrationIcon id={integration.id} icon={integration.icon} size={22} />
                  <h3>{integration.name}</h3>
                </div>
              ) : (
                <button className={styles.mBack} onClick={goList}>
                  <ChevronLeft size={18} />
                  <IntegrationIcon id={integration.id} icon={integration.icon} size={18} />
                  {integration.name}
                </button>
              )}
              <button className={styles.modalClose} onClick={requestCloseManage}>
                <X size={18} />
              </button>
            </div>

            <div className={`${styles.modalBody} ${layout.inModal}`}>
              {managedAccounts === null ? (
                <SettingsSection>
                  <SettingsEmpty>{t('settings:integrations.manage.loadFailed')}</SettingsEmpty>
                </SettingsSection>
              ) : page === 'list' ? (
                /* ---- Main page: account list + integration settings ---- */
                <>
                  <SettingsSection
                    title={t('settings:integrations.sections.accounts')}
                    actions={
                      <Button
                        variant="secondary"
                        onClick={handleAddAccount}
                        disabled={adding}
                        icon={adding ? <Loader2 size={14} className={styles.spinning} /> : <Plus size={14} />}
                      >
                        {adding
                          ? t('settings:integrations.manage.waitingSignIn')
                          : t('settings:integrations.manage.addAccount')}
                      </Button>
                    }
                  >
                    {accounts.length === 0 && (
                      <SettingsEmpty>{t('settings:integrations.manage.noAccounts')}</SettingsEmpty>
                    )}
                    {accounts.map(account => {
                      const marked = staged?.disconnect.includes(account.identity) ?? false
                      const meta = account.identity === effectivePrimary
                        ? t('settings:integrations.manage.default')
                        : marked
                          ? t('settings:integrations.manage.willDisconnect')
                          : ''
                      // Nickname first (staged edit wins); the identity can be an
                      // opaque id (e.g. a token fingerprint), so it stays in the tooltip.
                      const nickname = staged && account.identity in staged.aliases
                        ? staged.aliases[account.identity]
                        : account.alias
                      const name = nickname || account.identity
                      const open = () => {
                        setSelectedAccountIdentity(account.identity)
                        setManagePage('account')
                      }
                      return (
                        <SettingsRow
                          key={account.identity}
                          label={<span title={account.identity}>{name}</span>}
                          icon={accountDot(account)}
                          warning={isProblem(account) || account.sessionState === 'reconnecting' ? stateLabel(account) : undefined}
                          muted={marked}
                          onClick={open}
                        >
                          {meta && <span className={layout.meta}>{meta}</span>}
                          <IconButton
                            icon={<ChevronRight size={16} />}
                            tooltip={t('common:actions.edit')}
                            aria-label={`${t('common:actions.edit')}: ${name}`}
                            onClick={e => {
                              e.stopPropagation()
                              open()
                            }}
                          />
                        </SettingsRow>
                      )
                    })}
                  </SettingsSection>

                  {integration.id === 'figma' && <FigmaCanvasSettings accounts={accounts.filter(a => !staged?.disconnect.includes(a.identity))} />}

                  {hasConfig && (
                    <ConfigFields
                      integrationId={integration.id}
                      title={t('settings:integrations.manage.settingsHeading', { name: integration.name })}
                      tip={t('settings:integrations.manage.settingsScope', { name: integration.name })}
                      loading={configLoading}
                      schema={integration.config_fields ?? []}
                      values={configValues}
                      onChange={setConfigValues}
                    />
                  )}
                </>
              ) : selectedAccount ? (
                /* ---- Account detail page ---- */
                (() => {
                  const aliasValue =
                    staged && selectedAccount.identity in staged.aliases
                      ? (staged.aliases[selectedAccount.identity] ?? '')
                      : (selectedAccount.alias ?? '')
                  const listenValue =
                    staged && selectedAccount.identity in staged.listen
                      ? staged.listen[selectedAccount.identity]
                      : selectedAccount.listen
                  const isDefault = selectedAccount.identity === effectivePrimary
                  const attention = [
                    ...(isProblem(selectedAccount) || selectedAccount.sessionState === 'reconnecting' ? [stateLabel(selectedAccount)] : []),
                    ...(selectedMarked ? [t('settings:integrations.manage.willDisconnectNote')] : []),
                  ]
                  return (
                    <>
                    <SettingsSection>
                      <SettingsRow
                        label={<span title={selectedAccount.identity}>{selectedAccount.identity}</span>}
                        icon={accountDot(selectedAccount)}
                        warning={attention.length ? attention : undefined}
                        muted={selectedMarked}
                      >
                        {isDefault ? (
                          <span className={layout.meta}>{t('settings:integrations.manage.default')}</span>
                        ) : selectedMarked ? (
                          <span className={layout.meta}>{t('settings:integrations.manage.willDisconnect')}</span>
                        ) : (
                          <Button
                            variant="secondary"
                            onClick={() => stagePrimary(integration.id, selectedAccount)}
                          >
                            {t('settings:integrations.manage.makeDefault')}
                          </Button>
                        )}
                      </SettingsRow>

                      {selectedAccount.sessionState === 'needs_relink' && (
                        <SettingsRow
                          label={stateLabel(selectedAccount)}
                          warning={t('settings:integrations.manage.relinkNotice')}
                        >
                          <Button variant="primary" onClick={relink}>{t('settings:integrations.manage.relink')}</Button>
                        </SettingsRow>
                      )}
                    </SettingsSection>

                    <SettingsSection>
                      <SettingsRow
                        label={t('settings:integrations.manage.nickname')}
                        tip={t('settings:integrations.manage.nicknameHint')}
                      >
                        <SettingsInput
                          id={`alias-${selectedAccount.identity}`}
                          type="text"
                          aria-label={t('settings:integrations.manage.nickname')}
                          placeholder={t('settings:integrations.manage.nicknamePlaceholder')}
                          value={aliasValue}
                          onChange={e => stageAlias(integration.id, selectedAccount, e.target.value)}
                        />
                      </SettingsRow>

                      {integration.supports_listening !== false && (
                        <SettingsRow
                          label={t('settings:integrations.manage.listenLabel')}
                          tip={t('settings:integrations.manage.listenDesc')}
                        >
                          <SettingsToggle
                            label={t('settings:integrations.manage.listenLabel')}
                            checked={listenValue}
                            onChange={checked => stageListen(integration.id, selectedAccount, checked)}
                          />
                        </SettingsRow>
                      )}
                    </SettingsSection>
                    </>
                  )
                })()
              ) : null}
            </div>

            {/* One footer for the whole modal: Save commits account changes and
                settings together. On an account page, Disconnect (or Keep
                account) sits at the left end of the same row. */}
            {managedAccounts !== null && (
              <div className={styles.modalFooter}>
                {page === 'account' && selectedAccount && (
                  <div className={tabStyles.footerStart}>
                    {selectedMarked ? (
                      <Button
                        variant="secondary"
                        onClick={() => stageDisconnect(integration.id, selectedAccount.identity, false)}
                        disabled={busy}
                      >
                        {t('settings:integrations.manage.keepAccount')}
                      </Button>
                    ) : (
                      <Button
                        variant="danger"
                        onClick={() => stageDisconnect(integration.id, selectedAccount.identity, true)}
                        disabled={busy}
                      >
                        {t('settings:integrations.manage.disconnect')}
                      </Button>
                    )}
                  </div>
                )}
                <Button
                  variant="secondary"
                  onClick={discardAll}
                  disabled={!anyDirty || busy}
                >
                  {t('settings:integrations.manage.discard')}
                </Button>
                <Button
                  variant="primary"
                  onClick={saveAll}
                  disabled={!anyDirty || busy}
                  icon={spinner(busy)}
                >
                  {busy ? t('common:status.saving') : t('common:actions.save')}
                </Button>
              </div>
            )}
          </div>
        </div>
        )
      })()}

      {/* Slow-disconnect overlay — shown until the backend confirms via
          ``integration_disconnect_result``. */}
      {pendingOp && (
        <div className={styles.modalOverlay}>
          <div className={styles.modalContent} style={{ minWidth: 320, maxWidth: 400 }}>
            <div className={styles.whatsappLoading}>
              <Loader2 size={48} className={styles.spinning} />
              <p style={{ marginTop: 16, fontWeight: 500 }}>
                {pendingOp.kind === 'disconnect' ? t('settings:integrations.overlay.disconnecting', { label: pendingOp.label }) : t('settings:integrations.overlay.connecting', { label: pendingOp.label })}
              </p>
              <p style={{ marginTop: 8, fontSize: 12, opacity: 0.7 }}>
                {t('settings:integrations.overlay.takesTime')}
              </p>
            </div>
          </div>
        </div>
      )}

      {/* Confirm Modal */}
      <ConfirmModal {...confirmModalProps} />
    </>
  )
}
