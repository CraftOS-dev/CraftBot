import { useState, useEffect, useRef } from 'react'
import {
  FileText,
  RotateCcw,
  Loader2,
  Download,
  RefreshCw,
  Upload,
  Trash2,
  PackageOpen,
  Compass,
  Import,
} from 'lucide-react'
import {
  Button,
  IconButton,
  ConfirmModal,
  ResetModal,
  ImportProfileModal,
  type ImportMode,
  type ProfileBundleManifest,
  type ProfileBundlePreview,
} from '../../components/ui'
import { useTranslation } from 'react-i18next'
import { useTheme } from '../../contexts/ThemeContext'
import { useToast } from '../../contexts/ToastContext'
import {
  selectAgentProfilePictureHasCustom,
  selectAgentProfilePictureUrl,
} from '../../store/selectors/agent'
import { useTour } from '../../tour'
import { useConfirmModal, usePersistedState, useServerDraft } from '../../hooks'
import i18n, { setUiLanguage } from '../../i18n/config'
import { SUPPORTED_LANGUAGES, resolveSupportedLanguage } from '../../i18n/languages'
import { formatList } from '../../i18n/format'
import styles from './SettingsPage.module.css'
import {
  SettingsPanel,
  SettingsSection,
  SettingsRow,
  SettingsBlock,
  SettingsBlockActions,
  SettingsChevron,
  SettingsSelect,
  SettingsInput,
  settingsLayoutStyles as layout,
} from './SettingsLayout'
import { ImportAgentModal } from './ImportAgentModal'
import { useSettingsWebSocket } from './useSettingsWebSocket'
import { RemoteChangeHint } from './RemoteChangeHint'
import type { RootState } from '../../store'
import { useAppSelector, useAppDispatch } from '../../store/hooks'
import { resetUpdateCheck, type KeepAwakeMode } from '../../store/slices/generalSettingsSlice'
import { UI_STATE, type ThemePreference } from '../../store/uiState'
import { RESOURCES, useResource } from '../../store/resources'
import {
  selectGeneralSettingsValues,
  selectUserMd,
  selectAgentMd,
  selectSoulMd,
  selectRoleMd,
  selectHasLoadedUserMd,
  selectHasLoadedAgentMd,
  selectHasLoadedSoulMd,
  selectHasLoadedRoleMd,
  selectUpdateChecked,
  selectUpdateAvailable,
  selectLatestVersion,
  selectUpdateBranch,
  selectUpdatePhase,
  selectUpdateSessions,
} from '../../store/selectors/generalSettings'
import { selectVersion } from '../../store/selectors/connection'

// Get initial agent name from localStorage or default
function getInitialAgentName(): string {
  return localStorage.getItem('craftbot-agent-name') || 'CraftBot'
}

// Get initial UI language from the already-resolved i18n instance
function getInitialLanguage(): string {
  return i18n.language || 'en'
}

// Tooltips are plain text: drop the <0>/<1> markup the inline copy carries.
const plain = (text: string) => text.replace(/<\/?\d+>/g, '')

type ConfirmFn = ReturnType<typeof useConfirmModal>['confirm']

export function GeneralSettings() {
  const { t } = useTranslation(['settings', 'common'])
  const { send, onMessage, isConnected } = useSettingsWebSocket()
  const { showToast } = useToast()
  const agentProfilePictureUrl = useAppSelector(selectAgentProfilePictureUrl)
  const agentProfilePictureHasCustom = useAppSelector(selectAgentProfilePictureHasCustom)
  const { startTour } = useTour()
  const version = useAppSelector(selectVersion)
  const dispatch = useAppDispatch()
  // The theme is owned by ThemeContext (persisted UI state).
  const { preference: themePreference, setTheme: setThemePreference } = useTheme()

  // Saved name + language, cached in generalSettingsSlice and kept fresh by
  // ResourceSync. The fields are drafts over them: a change applies at once
  // (the name when the field is left or Enter is pressed) and the server's
  // reply settles the draft.
  const savedSettings = useAppSelector(selectGeneralSettingsValues)
  useResource(RESOURCES.generalSettings)
  // Server value is authoritative; normalize to a supported UI language.
  const savedLanguage = savedSettings?.language
    ? resolveSupportedLanguage(savedSettings.language) ?? 'en'
    : null
  const agentNameDraft = useServerDraft(savedSettings?.agentName || getInitialAgentName())
  const themeDraft = useServerDraft<string>(themePreference)
  const languageDraft = useServerDraft(savedLanguage ?? getInitialLanguage())
  const keepAwakeDraft = useServerDraft<string>(savedSettings?.keepAwake || 'working')
  const { reset: settleAgentName } = agentNameDraft
  const { reset: settleLanguage } = languageDraft
  const { reset: settleKeepAwake } = keepAwakeDraft
  const [isResetting, setIsResetting] = useState(false)
  const [showResetModal, setShowResetModal] = useState(false)
  // Set while this tab's settings_update is in flight; only its reply
  // settles the drafts.
  const savingSettingsRef = useRef(false)

  // Agent profile picture
  const [profilePictureUrl, setProfilePictureUrl] = useState<string>(agentProfilePictureUrl)
  const [hasCustomPicture, setHasCustomPicture] = useState<boolean>(agentProfilePictureHasCustom)
  const [isUploadingPicture, setIsUploadingPicture] = useState(false)
  const pictureInputRef = useRef<HTMLInputElement | null>(null)

  // Agent profile bundle (import/export)
  const [isExportingProfile, setIsExportingProfile] = useState(false)
  const [showImportModal, setShowImportModal] = useState(false)
  const [importBundleToken, setImportBundleToken] = useState<string | null>(null)
  const [importManifest, setImportManifest] = useState<ProfileBundleManifest | null>(null)
  const [importPreview, setImportPreview] = useState<ProfileBundlePreview | null>(null)
  const [importError, setImportError] = useState<string | null>(null)
  const [isApplyingImport, setIsApplyingImport] = useState(false)
  const profileImportInputRef = useRef<HTMLInputElement | null>(null)
  const [showImportAgent, setShowImportAgent] = useState(false)

  // Keep local preview in sync with the central context value (e.g. after reconnect)
  useEffect(() => {
    setProfilePictureUrl(agentProfilePictureUrl)
  }, [agentProfilePictureUrl])
  useEffect(() => {
    setHasCustomPicture(agentProfilePictureHasCustom)
  }, [agentProfilePictureHasCustom])

  const [showAdvanced, setShowAdvanced] = usePersistedState(UI_STATE.settings.generalShowAdvanced)

  // Update state: result is cached in slice; in-progress flow is local.
  const updateAvailable = useAppSelector(selectUpdateAvailable)
  const latestVersion = useAppSelector(selectLatestVersion)
  // Non-empty only when this checkout is off the main update channel.
  const updateBranch = useAppSelector(selectUpdateBranch)
  // Same tag, new commits on main: showing two identical versions reads as a
  // bug, so the copy talks about the channel instead.
  const isSameVersionUpdate = updateAvailable && latestVersion === version
  const updateCheckDone = useAppSelector(selectUpdateChecked)
  const isCheckingUpdate = !updateCheckDone
  const updatePhase = useAppSelector(selectUpdatePhase)
  const updateSessions = useAppSelector(selectUpdateSessions)
  const [updateMessage, setUpdateMessage] = useState('')

  // Confirm modal
  const { modalProps: confirmModalProps, confirm } = useConfirmModal()

  // The saved language drives the UI language.
  useEffect(() => {
    if (savedLanguage) setUiLanguage(savedLanguage)
  }, [savedLanguage])

  // Results of this view's own requests.
  useEffect(() => {
    const cleanups = [
      onMessage('agent_profile_picture_upload', (data: unknown) => {
        const d = data as { success: boolean; url?: string; has_custom?: boolean; error?: string }
        setIsUploadingPicture(false)
        if (d.success && d.url) {
          setProfilePictureUrl(d.url)
          setHasCustomPicture(d.has_custom ?? true)
        } else {
          showToast('error', d.error || t('common:status.uploadFailed'))
        }
      }),
      onMessage('agent_profile_picture_remove', (data: unknown) => {
        const d = data as { success: boolean; url?: string; has_custom?: boolean; error?: string }
        if (d.success) {
          setProfilePictureUrl(d.url || '/api/agent-profile-picture')
          setHasCustomPicture(d.has_custom ?? false)
        } else {
          showToast('error', d.error || t('common:status.removeFailed'))
        }
      }),
      onMessage('settings_update', (data: unknown) => {
        if (!savingSettingsRef.current) return
        savingSettingsRef.current = false
        const d = data as { success: boolean }
        if (d.success) {
          settleAgentName()
          settleLanguage()
          settleKeepAwake()
        } else {
          showToast('error', t('common:status.saveFailed'))
        }
      }),
      onMessage('reset', (data: unknown) => {
        const d = data as { success: boolean; error?: string }
        setIsResetting(false)
        if (d.success) showToast('success', t('settings:general.reset.success'))
        else showToast('error', d.error || t('settings:general.reset.failed'))
      }),
      // update_check_result is handled by generalSettingsSlice via the registry.
      onMessage('update_progress', (data: unknown) => {
        const d = data as { message: string }
        setUpdateMessage(d.message)
      }),
    ]

    return () => {
      cleanups.forEach(cleanup => cleanup())
    }
  }, [onMessage, settleAgentName, settleLanguage, settleKeepAwake, showToast, t])

  // Auto-check for updates (only on first mount of this session)
  useEffect(() => {
    if (isConnected && !updateCheckDone) send('check_update')
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isConnected, send])

  /** Saves name, theme and language; `next` carries the value just changed. */
  const saveSettings = (next: { agentName?: string; theme?: string; language?: string } = {}) => {
    const agentName = (next.agentName ?? agentNameDraft.value).trim() || getInitialAgentName()
    const theme = next.theme ?? themeDraft.value
    const language = next.language ?? languageDraft.value

    localStorage.setItem('craftbot-agent-name', agentName)
    // ThemeContext applies (and resolves 'system') and persists the choice.
    setThemePreference(theme as ThemePreference)
    themeDraft.reset()
    setUiLanguage(language)

    // The backend's reply settles the name and language drafts.
    savingSettingsRef.current = true
    send('settings_update', { settings: { agentName, theme, language } })
  }

  const saveKeepAwake = (keepAwake: KeepAwakeMode) => {
    keepAwakeDraft.set(keepAwake)
    savingSettingsRef.current = true
    send('settings_update', { settings: { keepAwake } })
  }

  const commitAgentName = () => {
    if (!agentNameDraft.isDirty) return
    if (!agentNameDraft.value.trim()) {
      agentNameDraft.acceptRemote()
      return
    }
    saveSettings()
  }

  const handlePictureChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    e.target.value = ''  // allow re-selecting the same file later
    if (!file) return

    setIsUploadingPicture(true)

    const reader = new FileReader()
    reader.onload = () => {
      const result = reader.result as string
      // Strip data URL prefix → raw base64
      const base64 = result.includes(',') ? result.split(',', 2)[1] : result
      send('agent_profile_picture_upload', {
        name: file.name,
        mimeType: file.type || 'application/octet-stream',
        content: base64,
      })
    }
    reader.onerror = () => {
      setIsUploadingPicture(false)
      showToast('error', t('common:status.couldNotReadFile'))
    }
    reader.readAsDataURL(file)
  }

  const handleResetConfirm = (components: string[]) => {
    setShowResetModal(false)
    if (components.length === 0) return
    setIsResetting(true)
    send('reset', { components })
  }

  const handleCheckUpdate = () => {
    dispatch(resetUpdateCheck())
    setUpdateMessage('')
    send('check_update')
  }

  const handleDoUpdate = () => {
    confirm({
      title: t('settings:general.update.confirmTitle'),
      message: latestVersion === version
        ? t('settings:general.update.confirmMessageMain')
        : t('settings:general.update.confirmMessage', { version: latestVersion }),
      confirmText: t('settings:general.update.confirmButton'),
      variant: 'danger',
    }, () => {
      setUpdateMessage('')
      send('do_update')
    })
  }

  // ─── Agent profile bundle ───────────────────────────────────────────

  const handleExportProfile = async () => {
    setIsExportingProfile(true)
    try {
      const response = await fetch('/api/profile/export')
      if (!response.ok) {
        const body = await response.json().catch(() => ({}))
        throw new Error(body.error || t('settings:general.profile.exportFailedStatus', { status: response.status }))
      }
      const blob = await response.blob()
      const disposition = response.headers.get('Content-Disposition') || ''
      const match = /filename="([^"]+)"/.exec(disposition)
      const filename = match ? match[1] : 'agent-profile.craftbot'

      const url = URL.createObjectURL(blob)
      const link = document.createElement('a')
      link.href = url
      link.download = filename
      document.body.appendChild(link)
      link.click()
      link.remove()
      URL.revokeObjectURL(url)

      showToast('success', t('settings:general.profile.exported'))
    } catch (err) {
      showToast('error', err instanceof Error ? err.message : t('settings:general.profile.exportFailed'))
    } finally {
      setIsExportingProfile(false)
    }
  }

  const handleProfileFileSelected = async (
    e: React.ChangeEvent<HTMLInputElement>
  ) => {
    const file = e.target.files?.[0]
    e.target.value = ''
    if (!file) return

    setImportManifest(null)
    setImportPreview(null)
    setImportError(null)
    setImportBundleToken(null)
    setShowImportModal(true)

    try {
      const form = new FormData()
      form.append('file', file)
      const response = await fetch('/api/profile/inspect', {
        method: 'POST',
        body: form,
      })
      const data = await response.json()
      if (!response.ok || !data.success) {
        throw new Error(data.error || t('settings:general.profile.couldNotReadBundle'))
      }
      setImportManifest(data.manifest)
      setImportPreview(data.preview)
      setImportBundleToken(data.bundle_token)
    } catch (err) {
      const msg = err instanceof Error ? err.message : t('settings:general.profile.couldNotReadBundle')
      setImportError(msg)
    }
  }

  const handleImportCancel = () => {
    setShowImportModal(false)
    setImportManifest(null)
    setImportPreview(null)
    setImportError(null)
    setImportBundleToken(null)
  }

  const handleImportApply = async (mode: ImportMode) => {
    if (!importBundleToken) return
    setIsApplyingImport(true)
    setImportError(null)
    try {
      const response = await fetch('/api/profile/import', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ bundle_token: importBundleToken, mode }),
      })
      const data = await response.json()
      if (!response.ok || !data.success) {
        throw new Error(data.error || t('settings:general.profile.importFailed'))
      }

      const summary = data.summary || {}
      const parts: string[] = []
      if (summary.skills_added?.length) {
        parts.push(t('settings:general.profile.skillCount', { count: summary.skills_added.length }))
      }
      if (summary.mcp_added?.length) {
        parts.push(t('settings:general.profile.mcpCount', { count: summary.mcp_added.length }))
      }
      const agentAppCount =
        (summary.agent_app_added?.length || 0) + (summary.agent_app_renamed?.length || 0)
      if (agentAppCount) {
        parts.push(t('settings:general.profile.agentAppCount', { count: agentAppCount }))
      }
      const what = parts.length > 0 ? formatList(parts) : t('settings:general.profile.profileWord')

      showToast(
        data.framework_install_errors?.length ? 'error' : 'success',
        mode === 'overwrite'
          ? t('settings:general.profile.importedOverwrite', { what })
          : t('settings:general.profile.importedMerge', { what }),
        undefined,
        {
          detail: [
            data.framework_install_message,
            ...(data.framework_install_errors || []).map(
              (e: { package: { from?: string }; error: string }) => `${e.package.from || 'App'}: ${e.error}`,
            ),
          ].filter(Boolean).join(' ') || undefined,
        },
      )
      setShowImportModal(false)
      setImportManifest(null)
      setImportPreview(null)
      setImportBundleToken(null)
    } catch (err) {
      const msg = err instanceof Error ? err.message : t('settings:general.profile.importFailed')
      setImportError(msg)
    } finally {
      setIsApplyingImport(false)
    }
  }

  // ─── Updates row ────────────────────────────────────────────────────

  const updateTip: string[] | undefined = updateCheckDone && updateAvailable
    ? [
        ...(isSameVersionUpdate ? [] : [t('settings:general.update.latestVersion', { latestVersion })]),
        isSameVersionUpdate
          ? t('settings:general.update.availableBodyMain')
          : t('settings:general.update.availableBodyGeneric'),
      ]
    : updateCheckDone && updateBranch
      ? [plain(t('settings:general.update.onBranch', { branch: updateBranch }))]
      : undefined

  const updateControl = isCheckingUpdate ? (
    <Button variant="secondary" disabled icon={<Loader2 size={14} className={styles.spinning} />}>
      {t('settings:general.update.checkingButton')}
    </Button>
  ) : updatePhase === 'waiting' ? (
    <>
      <Button variant="secondary" onClick={() => send('update_cancel')}>
        {t('common:actions.cancel')}
      </Button>
      <Button variant="primary" onClick={() => send('update_now')} icon={<Download size={14} />}>
        {t('settings:general.update.updateNow')}
      </Button>
    </>
  ) : updatePhase === 'installing' ? (
    <Button variant="primary" disabled icon={<Loader2 size={14} className={styles.spinning} />}>
      {t('settings:general.update.updatingButton')}
    </Button>
  ) : updateAvailable ? (
    <Button variant="primary" onClick={handleDoUpdate} icon={<Download size={14} />}>
      {isSameVersionUpdate
        ? t('settings:general.update.updateToLatest')
        : t('settings:general.update.updateButton', { latestVersion })}
    </Button>
  ) : (
    <Button variant="secondary" onClick={handleCheckUpdate} icon={<RefreshCw size={14} />}>
      {t('settings:general.update.checkButton')}
    </Button>
  )

  return (
    <SettingsPanel title={t('settings:nav.general')}>
      <SettingsSection title={t('settings:general.sections.agent')}>
        <SettingsRow label={t('settings:general.avatar.label')} tip={t('settings:general.avatar.hint')}>
          <img src={profilePictureUrl} alt={t('settings:general.avatar.alt')} className={layout.thumb} />
          <input
            ref={pictureInputRef}
            type="file"
            accept="image/png,image/jpeg,image/webp,image/gif"
            onChange={handlePictureChange}
            style={{ display: 'none' }}
          />
          {hasCustomPicture && (
            <Button
              variant="secondary"
              onClick={() => send('agent_profile_picture_remove')}
              disabled={isUploadingPicture}
              icon={<Trash2 size={14} />}
            >
              {t('common:actions.remove')}
            </Button>
          )}
          <Button
            variant="secondary"
            onClick={() => pictureInputRef.current?.click()}
            disabled={isUploadingPicture}
            icon={isUploadingPicture ? <Loader2 size={14} className={styles.spinning} /> : <Upload size={14} />}
          >
            {isUploadingPicture ? t('common:status.uploading') : t('common:actions.upload')}
          </Button>
        </SettingsRow>
        <SettingsRow label={t('settings:general.agentName.label')}>
          <SettingsInput
            type="text"
            value={agentNameDraft.value}
            onChange={(e) => agentNameDraft.set(e.target.value)}
            onBlur={commitAgentName}
            onKeyDown={(e) => { if (e.key === 'Enter') e.currentTarget.blur() }}
            placeholder={t('settings:general.agentName.placeholder')}
          />
        </SettingsRow>
        <SettingsRow label={t('settings:general.keepAwake.label')} tip={t('settings:general.keepAwake.hint')}>
          <SettingsSelect
            value={keepAwakeDraft.value}
            onChange={(e) => saveKeepAwake(e.target.value as KeepAwakeMode)}
          >
            <option value="working">{t('settings:general.keepAwake.working')}</option>
            <option value="always">{t('settings:general.keepAwake.always')}</option>
            <option value="never">{t('settings:general.keepAwake.never')}</option>
          </SettingsSelect>
        </SettingsRow>
      </SettingsSection>

      <SettingsSection title={t('settings:general.sections.interface')}>
        <SettingsRow label={t('settings:general.theme.label')}>
          <SettingsSelect
            value={themeDraft.value}
            onChange={(e) => { themeDraft.set(e.target.value); saveSettings({ theme: e.target.value }) }}
          >
            <option value="dark">{t('settings:general.theme.dark')}</option>
            <option value="light">{t('settings:general.theme.light')}</option>
            <option value="system">{t('settings:general.theme.system')}</option>
          </SettingsSelect>
        </SettingsRow>
        <SettingsRow label={t('settings:general.language.label')}>
          <SettingsSelect
            value={languageDraft.value}
            onChange={(e) => { languageDraft.set(e.target.value); saveSettings({ language: e.target.value }) }}
          >
            {SUPPORTED_LANGUAGES.map(l => (
              <option key={l.code} value={l.code}>{l.label}</option>
            ))}
          </SettingsSelect>
        </SettingsRow>
        <SettingsRow label={t('settings:general.tour.label')}>
          <Button
            variant="secondary"
            icon={<Compass size={14} />}
            onClick={() => startTour('core', { restart: true })}
          >
            {t('settings:general.tour.button')}
          </Button>
        </SettingsRow>
      </SettingsSection>

      <SettingsSection title={t('settings:general.update.title')}>
        <SettingsRow label={t('settings:general.update.currentVersion', { version })} tip={updateTip}>
          {updateControl}
        </SettingsRow>
        {(updateMessage || updatePhase === 'waiting') && (
          <SettingsBlock>
            <div className={layout.message} role="status">
              {updatePhase === 'waiting'
                ? t('settings:general.update.waiting', { count: updateSessions })
                : updateMessage}
            </div>
          </SettingsBlock>
        )}
      </SettingsSection>

      <SettingsSection title={t('settings:general.sections.data')}>
        <SettingsRow
          label={t('settings:general.profile.title')}
          tip={plain(t('settings:general.profile.description'))}
        >
          <input
            ref={profileImportInputRef}
            type="file"
            accept=".craftbot,application/octet-stream,application/zip"
            onChange={handleProfileFileSelected}
            style={{ display: 'none' }}
          />
          <Button
            variant="secondary"
            onClick={() => profileImportInputRef.current?.click()}
            disabled={isApplyingImport}
            icon={<PackageOpen size={14} />}
          >
            {t('settings:general.profile.import')}
          </Button>
          <Button
            variant="secondary"
            onClick={handleExportProfile}
            disabled={isExportingProfile}
            icon={isExportingProfile ? <Loader2 size={14} className={styles.spinning} /> : <Download size={14} />}
          >
            {isExportingProfile ? t('common:status.exporting') : t('settings:general.profile.export')}
          </Button>
        </SettingsRow>
        <SettingsRow label={t('settings:agentImport.title')} tip={t('settings:agentImport.tip')}>
          <Button variant="secondary" onClick={() => setShowImportAgent(true)} icon={<Import size={14} />}>
            {t('settings:agentImport.import')}
          </Button>
        </SettingsRow>
        <SettingsRow label={t('settings:general.reset.title')} tip={t('settings:general.reset.description')}>
          <Button
            variant="danger"
            onClick={() => setShowResetModal(true)}
            disabled={isResetting}
            icon={isResetting ? <Loader2 size={14} className={styles.spinning} /> : <RotateCcw size={14} />}
          >
            {isResetting ? t('settings:general.reset.resetting') : t('common:actions.reset')}
          </Button>
        </SettingsRow>
      </SettingsSection>

      {/* Advanced: a partition for advanced users, closed by default. Its
          content (the agent's configuration files) opens inside it. */}
      <SettingsSection
        title={t('settings:general.sections.advanced')}
        collapsed={!showAdvanced}
        onToggle={() => setShowAdvanced(!showAdvanced)}
      >
        <AgentFilesSection confirm={confirm} />
      </SettingsSection>

      <ConfirmModal {...confirmModalProps} />

      <ResetModal
        isOpen={showResetModal}
        onConfirm={handleResetConfirm}
        onCancel={() => setShowResetModal(false)}
      />

      {showImportAgent && <ImportAgentModal onClose={() => setShowImportAgent(false)} />}

      <ImportProfileModal
        isOpen={showImportModal}
        manifest={importManifest}
        preview={importPreview}
        isApplying={isApplyingImport}
        error={importError}
        onCancel={handleImportCancel}
        onApply={handleImportApply}
      />
    </SettingsPanel>
  )
}

// ── Agent files (Advanced) ─────────────────────────────────────────

/**
 * The USER.md / SOUL.md / ROLE.md / AGENT.md files, one row each inside the
 * Advanced card; a file's editor opens under its row, one at a time. Loads
 * the files while shown.
 */
function AgentFilesSection({ confirm }: { confirm: ConfirmFn }) {
  const { t } = useTranslation(['settings', 'common'])
  // Cached in generalSettingsSlice; fetched on first open and refetched when
  // a file is saved or restored from any tab.
  useResource(RESOURCES.agentFiles)
  const [openFile, setOpenFile] = useState<AgentFileName | null>(null)
  const toggle = (file: AgentFileName) => setOpenFile(current => (current === file ? null : file))

  const files: { filename: AgentFileName; tip: string; restoreMessage: string }[] = [
    {
      filename: 'USER.md',
      tip: t('settings:general.advanced.userDescription'),
      restoreMessage: t('settings:general.advanced.restoreConfirmMessage', { file: 'USER.md' }),
    },
    {
      filename: 'SOUL.md',
      tip: t('settings:general.advanced.soulDescription'),
      restoreMessage: t('settings:general.advanced.restoreConfirmMessageSoul'),
    },
    {
      filename: 'ROLE.md',
      tip: t('settings:general.advanced.roleDescription'),
      restoreMessage: t('settings:general.advanced.restoreConfirmMessage', { file: 'ROLE.md' }),
    },
    {
      filename: 'AGENT.md',
      tip: t('settings:general.advanced.agentDescription'),
      restoreMessage: t('settings:general.advanced.restoreConfirmMessage', { file: 'AGENT.md' }),
    },
  ]

  return (
    <>
      {files.map(file => (
        <AgentFileEditor
          key={file.filename}
          {...file}
          open={openFile === file.filename}
          onToggle={() => toggle(file.filename)}
          confirm={confirm}
        />
      ))}
    </>
  )
}

type AgentFileName = 'USER.md' | 'AGENT.md' | 'SOUL.md' | 'ROLE.md'

const AGENT_FILE_SELECTORS: Record<
  AgentFileName,
  { content: (state: RootState) => string; hasLoaded: (state: RootState) => boolean }
> = {
  'USER.md': { content: selectUserMd, hasLoaded: selectHasLoadedUserMd },
  'AGENT.md': { content: selectAgentMd, hasLoaded: selectHasLoadedAgentMd },
  'SOUL.md': { content: selectSoulMd, hasLoaded: selectHasLoadedSoulMd },
  'ROLE.md': { content: selectRoleMd, hasLoaded: selectHasLoadedRoleMd },
}

interface AgentFileEditorProps {
  filename: AgentFileName
  tip: string
  restoreMessage: string
  open: boolean
  onToggle: () => void
  confirm: ConfirmFn
}

/** A file's row; open, its editor under it. The draft survives closing. */
function AgentFileEditor({ filename, tip, restoreMessage, open, onToggle, confirm }: AgentFileEditorProps) {
  const { t } = useTranslation(['settings', 'common'])
  const { send, onMessage } = useSettingsWebSocket()
  const { showToast } = useToast()

  const savedContent = useAppSelector(AGENT_FILE_SELECTORS[filename].content)
  const hasLoaded = useAppSelector(AGENT_FILE_SELECTORS[filename].hasLoaded)
  // A draft over the saved file: a save no longer looks reverted after
  // switching tabs, and a load or save in another tab can't clobber an edit.
  const draft = useServerDraft(savedContent)
  const { reset: settleDraft, acceptRemote: loadLatest } = draft
  const draftValueRef = useRef(draft.value)
  draftValueRef.current = draft.value

  const [readFailed, setReadFailed] = useState(false)
  const isLoading = !hasLoaded && !readFailed
  const [isSaving, setIsSaving] = useState(false)
  const [isRestoring, setIsRestoring] = useState(false)
  // This tab's in-flight requests: the content it saved, and whether it
  // restored. Replies to other tabs' requests only update data.
  const savingContentRef = useRef<string | null>(null)
  const restoringRef = useRef(false)

  useEffect(() => {
    const cleanups = [
      onMessage('agent_file_read', (data: unknown) => {
        // Content goes to the slice; a failed read just stops the spinner.
        const d = data as { filename: string; success: boolean }
        if (d.filename === filename && !d.success) setReadFailed(true)
      }),
      onMessage('agent_file_write', (data: unknown) => {
        const d = data as { filename: string; success: boolean }
        const sent = savingContentRef.current
        if (d.filename !== filename || sent === null) return
        savingContentRef.current = null
        setIsSaving(false)
        // Typing that continued during the save stays an unsaved edit.
        if (d.success && draftValueRef.current === sent) settleDraft()
        if (d.success) showToast('success', `${filename}: ${t('common:status.saved')}`)
        else showToast('error', `${filename}: ${t('common:status.saveFailed')}`)
      }),
      onMessage('agent_file_restore', (data: unknown) => {
        // Content goes to the slice; this tab drops its edit for the default.
        const d = data as { filename: string; success: boolean }
        if (d.filename !== filename || !restoringRef.current) return
        restoringRef.current = false
        setIsRestoring(false)
        if (d.success) loadLatest()
      }),
    ]
    return () => cleanups.forEach(c => c())
  }, [filename, onMessage, settleDraft, loadLatest, showToast, t])

  const handleSave = () => {
    savingContentRef.current = draft.value
    setIsSaving(true)
    send('agent_file_write', { filename, content: draft.value })
  }

  const handleRestore = () => {
    confirm({
      title: t('settings:general.advanced.restoreConfirmTitle', { file: filename }),
      message: restoreMessage,
      confirmText: t('common:actions.restore'),
      variant: 'danger',
    }, () => {
      restoringRef.current = true
      setIsRestoring(true)
      send('agent_file_restore', { filename })
    })
  }

  return (
    <>
      <SettingsRow icon={<FileText size={16} />} label={filename} tip={tip} onClick={onToggle}>
        {draft.isDirty && !open && (
          <span
            className={`${layout.dot} ${layout.dotWarn}`}
            role="img"
            aria-label={t('common:status.unsavedChanges')}
            title={t('common:status.unsavedChanges')}
          />
        )}
        <IconButton
          icon={<SettingsChevron open={open} />}
          tooltip={filename}
          aria-label={filename}
          aria-expanded={open}
          onClick={(e) => { e.stopPropagation(); onToggle() }}
        />
      </SettingsRow>
      {open && (
        <SettingsBlock>
          {isLoading ? (
            <div className={styles.fileLoading}>
              <Loader2 size={20} className={styles.spinning} />
              <span>{t('settings:general.advanced.loading', { file: filename })}</span>
            </div>
          ) : (
            <textarea
              className={`${layout.textarea} ${layout.textareaTall}`}
              value={draft.value}
              onChange={(e) => draft.set(e.target.value)}
              placeholder={t('common:status.loading')}
              aria-label={filename}
              spellCheck={false}
            />
          )}
          <SettingsBlockActions>
            {draft.remoteChanged && <RemoteChangeHint onLoadLatest={loadLatest} />}
            <Button
              variant="secondary"
              onClick={handleRestore}
              disabled={isRestoring || isLoading}
              icon={isRestoring ? <Loader2 size={14} className={styles.spinning} /> : <RotateCcw size={14} />}
            >
              {isRestoring ? t('common:status.restoring') : t('common:actions.restoreDefault')}
            </Button>
            <Button
              variant="primary"
              onClick={handleSave}
              disabled={isSaving || isLoading || !draft.isDirty}
            >
              {isSaving ? t('common:status.saving') : t('common:actions.save')}
            </Button>
          </SettingsBlockActions>
        </SettingsBlock>
      )}
    </>
  )
}
