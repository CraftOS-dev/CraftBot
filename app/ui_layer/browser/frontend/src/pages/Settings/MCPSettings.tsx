import { useState, useEffect, useRef, useCallback } from 'react'
import {
  Loader2,
  Plus,
  Edit2,
  Trash2,
  RotateCcw,
  Braces,
  LogIn,
  LogOut,
  X,
} from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Button, IconButton, ConfirmModal, Modal, ModalBody, ModalFooter } from '../../components/ui'
import { useToast } from '../../contexts/ToastContext'
import { useConfirmModal, usePersistedState } from '../../hooks'
import { formatNumber, localeCompare } from '../../i18n/format'
import styles from './SettingsPage.module.css'
import {
  SettingsPanel,
  SettingsSearch,
  SettingsSection,
  SettingsRow,
  SettingsField,
  SettingsEmpty,
  SettingsToggle,
  settingsLayoutStyles as layout,
} from './SettingsLayout'
import { useSettingsWebSocket } from './useSettingsWebSocket'
import { MCPServerEditor } from './MCPServerEditor'
import { useAppDispatch, useAppSelector } from '../../store/hooks'
import {
  setEnabled as setMcpEnabled,
  removeServer as removeMcpServer,
  type MCPServerConfig,
} from '../../store/slices/mcpSettingsSlice'
import {
  selectMcpServers,
  selectMcpIsLoading,
  selectMcpHasLoaded,
} from '../../store/selectors/mcpSettings'
import { UI_STATE } from '../../store/uiState'
import { RESOURCES, useResource } from '../../store/resources'

type EditorState = { mode: 'create' } | { mode: 'edit'; server: MCPServerConfig } | null

export function MCPSettings() {
  const { t } = useTranslation(['settings', 'common'])
  const { send, onMessage } = useSettingsWebSocket()
  const { showToast } = useToast()
  const dispatch = useAppDispatch()

  // Slice-backed: list state cached across remounts.
  const servers = useAppSelector(selectMcpServers)
  const hasLoaded = useAppSelector(selectMcpHasLoaded)
  const isLoading = useAppSelector(selectMcpIsLoading) || !hasLoaded

  // Search and reload
  const [searchQuery, setSearchQuery] = usePersistedState(UI_STATE.settings.mcpSearch)
  const [isReloading, setIsReloading] = useState(false)
  const isReloadingRef = useRef(false)

  // Add-from-JSON modal state
  const [showAddModal, setShowAddModal] = useState(false)
  const [customJsonConfig, setCustomJsonConfig] = useState('')
  const [isAdding, setIsAdding] = useState(false)

  // Servers whose sign-in this view started, and which wait for the user in
  // the browser.
  const [signingIn, setSigningIn] = useState<string[]>([])

  // Form editor (add / edit one server)
  const [editor, setEditor] = useState<EditorState>(null)
  const closeEditor = useCallback(() => setEditor(null), [])

  // Confirm modal
  const { modalProps: confirmModalProps, confirm } = useConfirmModal()

  // The slice caches the list; ResourceSync fetches it when unloaded or stale
  // and refetches it whenever servers change. Mutations are also followed by
  // a fresh mcp_list from the backend, so nothing here re-requests it.
  useResource(RESOURCES.mcpServers)

  // Side-effect messages (toasts, modal close) for this view's own actions.
  useEffect(() => {
    const cleanups = [
      onMessage('mcp_list', (data: unknown) => {
        // Only the Reload button waits for the list.
        if (!isReloadingRef.current) return
        const d = data as { success: boolean; error?: string }
        isReloadingRef.current = false
        setIsReloading(false)
        if (d.success) showToast('success', t('settings:mcp.toast.reloaded'))
        else if (d.error) showToast('error', d.error)
      }),
      onMessage('mcp_enable', (data: unknown) => {
        const d = data as { success: boolean; error?: string }
        if (!d.success) showToast('error', d.error || t('settings:mcp.toast.enableFailed'))
      }),
      onMessage('mcp_disable', (data: unknown) => {
        const d = data as { success: boolean; error?: string }
        if (!d.success) showToast('error', d.error || t('settings:mcp.toast.disableFailed'))
      }),
      onMessage('mcp_sign_in', (data: unknown) => {
        const d = data as { success: boolean; cancelled: boolean; to_do?: string; name: string }
        setSigningIn(names => names.filter(name => name !== d.name))
        if (d.success) showToast('success', t('settings:mcp.signedIn', { name: d.name }))
        // Trying again would not help: it stays until the user has read it.
        else if (d.to_do) showToast('error', t('settings:mcp.signInToDo', { name: d.name }), undefined, { detail: d.to_do, sticky: true })
        else if (!d.cancelled) showToast('error', t('settings:mcp.signInFailed', { name: d.name }))
      }),
      onMessage('mcp_remove', (data: unknown) => {
        const d = data as { success: boolean; message?: string; error?: string }
        if (d.success) {
          showToast('success', d.message || t('settings:mcp.toast.removed'))
        } else {
          showToast('error', d.error || t('settings:mcp.toast.removeFailed'))
        }
      }),
      onMessage('mcp_add_json', (data: unknown) => {
        const d = data as { success: boolean; message?: string; error?: string }
        setIsAdding(false)
        if (d.success) {
          showToast('success', d.message || t('settings:mcp.toast.added'))
          setShowAddModal(false)
          setCustomJsonConfig('')
        } else {
          // The backend reports validation problems in `message`.
          showToast('error', d.error || d.message || t('settings:mcp.toast.addFailed'))
        }
      }),
    ]

    return () => cleanups.forEach(c => c())
  }, [onMessage, showToast, t])

  const query = (searchQuery || '').toLowerCase()
  const mcpList = servers
    .filter(s => !query
      || s.name.toLowerCase().includes(query)
      || (s.description && s.description.toLowerCase().includes(query)))
    .sort((a, b) => localeCompare(a.name, b.name))

  const totalServers = servers.length
  const enabledServers = servers.filter(s => s.enabled).length

  // Handlers
  const handleReloadServers = () => {
    // The mcp_list listener above clears the spinner and shows the toast.
    setIsReloading(true)
    isReloadingRef.current = true
    send('mcp_list')
  }

  const handleToggleServer = (name: string, enabled: boolean) => {
    if (enabled) {
      send('mcp_enable', { name })
    } else {
      send('mcp_disable', { name })
    }
    dispatch(setMcpEnabled({ name, enabled }))
  }

  const handleSignIn = (name: string) => {
    setSigningIn(names => [...names, name])
    send('mcp_sign_in', { name })
  }

  const handleRemoveServer = (name: string) => {
    confirm({
      title: t('settings:mcp.removeConfirmTitle'),
      message: t('settings:mcp.removeConfirmMessage', { name }),
      confirmText: t('common:actions.remove'),
      variant: 'danger',
    }, () => {
      send('mcp_remove', { name })
      dispatch(removeMcpServer(name))
    })
  }

  const handleAddCustomServer = () => {
    try {
      const config = JSON.parse(customJsonConfig)
      if (!config.name) {
        showToast('error', t('settings:mcp.validation.nameRequired'))
        return
      }
      setIsAdding(true)
      send('mcp_add_json', { name: config.name, config: customJsonConfig })
    } catch {
      showToast('error', t('settings:mcp.validation.invalidJson'))
    }
  }

  /** What needs attention on a server, shown as the row's warning tooltip. */
  const warningFor = (item: MCPServerConfig): string[] | undefined => {
    const lines: string[] = []
    if (item.invalid) lines.push(t('settings:mcp.invalidEntry', { error: item.error }))
    if (item.needs_config) lines.push(t('settings:mcp.needsConfig'))
    // Settings > Security did not start it; the reason says what to do.
    if (item.held_back) lines.push(item.held_back)
    // The row's Sign in button says it.
    else if (item.sign_in === 'required') return lines.length > 0 ? lines : undefined
    else if (item.enabled && item.status && !item.status.connected && item.status.error) {
      lines.push(t('settings:mcp.connectFailed', { error: item.status.error }))
    }
    return lines.length > 0 ? lines : undefined
  }

  return (
    <SettingsPanel
      title={t('settings:nav.mcps')}
      count={`${formatNumber(enabledServers)} / ${formatNumber(totalServers)}`}
      actions={
        <>
          <Button
            variant="secondary"
            onClick={handleReloadServers}
            disabled={isReloading}
            icon={isReloading ? <Loader2 size={14} className={styles.spinning} /> : <RotateCcw size={14} />}
          >
            {t('settings:mcp.reload')}
          </Button>
          <Button
            variant="secondary"
            onClick={() => setEditor({ mode: 'create' })}
            icon={<Plus size={14} />}
          >
            {t('settings:mcp.addServer')}
          </Button>
          <Button
            variant="secondary"
            onClick={() => setShowAddModal(true)}
            icon={<Braces size={14} />}
          >
            {t('settings:mcp.addJson')}
          </Button>
        </>
      }
    >
      <SettingsSearch
        value={searchQuery}
        onChange={setSearchQuery}
        placeholder={t('settings:mcp.search')}
      />

      <SettingsSection>
        {isLoading ? (
          <SettingsEmpty>{t('settings:mcp.loading')}</SettingsEmpty>
        ) : mcpList.length === 0 ? (
          <SettingsEmpty>
            {searchQuery ? t('settings:mcp.noMatch') : t('settings:mcp.noneConfigured')}
          </SettingsEmpty>
        ) : (
          mcpList.map(item => (
            <SettingsRow
              key={item.name}
              label={item.name}
              warning={warningFor(item)}
              muted={!item.enabled}
            >
              {signingIn.includes(item.name) ? (
                <Button
                  variant="secondary"
                  icon={<X size={14} />}
                  onClick={() => send('mcp_sign_in_cancel', { name: item.name })}
                >
                  {t('settings:mcp.cancelSignIn')}
                </Button>
              ) : item.enabled && item.sign_in === 'required' ? (
                <Button
                  variant="primary"
                  icon={<LogIn size={14} />}
                  onClick={() => handleSignIn(item.name)}
                >
                  {t('settings:mcp.signIn')}
                </Button>
              ) : item.sign_in === 'signed_in' ? (
                <IconButton
                  icon={<LogOut size={16} />}
                  tooltip={t('settings:mcp.signOut')}
                  onClick={() => send('mcp_sign_out', { name: item.name })}
                />
              ) : null}
              {!item.invalid && (
                <IconButton
                  icon={<Edit2 size={16} />}
                  tooltip={t('settings:mcp.configure')}
                  onClick={() => setEditor({ mode: 'edit', server: item })}
                />
              )}
              <IconButton
                icon={<Trash2 size={16} />}
                tooltip={t('settings:mcp.remove')}
                onClick={() => handleRemoveServer(item.name)}
              />
              <SettingsToggle
                checked={item.enabled}
                disabled={item.invalid}
                label={item.name}
                onChange={(checked) => handleToggleServer(item.name, checked)}
              />
            </SettingsRow>
          ))
        )}
      </SettingsSection>

      {/* Add Custom Server (JSON) Modal */}
      <Modal
        isOpen={showAddModal}
        onClose={() => setShowAddModal(false)}
        size="md"
        title={t('settings:mcp.add.title')}
      >
        <ModalBody className={layout.inModal}>
          <SettingsSection>
            <SettingsField label={t('settings:mcp.add.label')} tip={t('settings:mcp.add.desc')}>
              <textarea
                className={layout.textarea}
                aria-label={t('settings:mcp.add.label')}
                value={customJsonConfig}
                onChange={(e) => setCustomJsonConfig(e.target.value)}
                placeholder={`{
  "name": "my-server",
  "description": "My remote MCP server",
  "transport": "http",
  "url": "https://example.com/mcp",
  "headers": { "Authorization": "Bearer \${TOKEN}" },
  "env": { "TOKEN": "" }
}`}
                rows={10}
                spellCheck={false}
              />
            </SettingsField>
          </SettingsSection>
        </ModalBody>
        <ModalFooter>
          <Button variant="secondary" onClick={() => setShowAddModal(false)}>
            {t('common:actions.cancel')}
          </Button>
          <Button
            variant="primary"
            onClick={handleAddCustomServer}
            disabled={isAdding || !customJsonConfig.trim()}
          >
            {isAdding ? t('settings:mcp.add.adding') : t('settings:mcp.add.submit')}
          </Button>
        </ModalFooter>
      </Modal>

      {editor && (
        <MCPServerEditor
          mode={editor.mode}
          server={editor.mode === 'edit' ? editor.server : null}
          onClose={closeEditor}
        />
      )}

      {/* Confirm Modal */}
      <ConfirmModal {...confirmModalProps} />
    </SettingsPanel>
  )
}
