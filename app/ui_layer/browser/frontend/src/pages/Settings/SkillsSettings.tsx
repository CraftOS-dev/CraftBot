import { useState, useEffect } from 'react'
import { useNavigate } from 'react-router-dom'
import {
  Loader2,
  Plus,
  Trash2,
  RotateCcw,
  Wrench,
  Play,
} from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Button, IconButton, ConfirmModal, Modal, ModalBody, ModalFooter } from '../../components/ui'
import { useToast } from '../../contexts/ToastContext'
import { useConfirmModal, usePersistedState } from '../../hooks'
import { formatList, formatNumber, localeCompare } from '../../i18n/format'
import styles from './SettingsPage.module.css'
import tabStyles from './SkillsSettings.module.css'
import {
  SettingsPanel,
  SettingsSearch,
  SettingsSection,
  SettingsRow,
  SettingsField,
  SettingsEmpty,
  SettingsToggle,
  SettingsInput,
  settingsLayoutStyles as layout,
} from './SettingsLayout'
import { useSettingsWebSocket } from './useSettingsWebSocket'
import { useAppDispatch, useAppSelector } from '../../store/hooks'
import {
  setEnabled as setSkillEnabled,
  removeSkill,
  type SkillConfig,
} from '../../store/slices/skillsSettingsSlice'
import {
  selectSkills,
  selectTotalSkills,
  selectEnabledSkills,
  selectSkillsHasLoaded,
} from '../../store/selectors/skillsSettings'
import { UI_STATE } from '../../store/uiState'
import { RESOURCES, useResource } from '../../store/resources'

interface SkillInfo extends SkillConfig {
  argument_hint?: string
  allowed_tools?: string[]
  instructions?: string
}

export function SkillsSettings() {
  const { t } = useTranslation(['settings', 'common'])
  const { send, onMessage } = useSettingsWebSocket()
  const { showToast } = useToast()
  const navigate = useNavigate()
  const dispatch = useAppDispatch()

  // Slice-backed
  const skills = useAppSelector(selectSkills)
  const totalSkills = useAppSelector(selectTotalSkills)
  const enabledSkills = useAppSelector(selectEnabledSkills)
  const hasLoaded = useAppSelector(selectSkillsHasLoaded)
  const isLoading = !hasLoaded

  // Search
  const [searchQuery, setSearchQuery] = usePersistedState(UI_STATE.settings.skillsSearch)

  // Install modal state
  const [showInstallModal, setShowInstallModal] = useState(false)
  const [installSource, setInstallSource] = useState('')
  const [isInstalling, setIsInstalling] = useState(false)
  // The security scan blocked the last install, and why: offer "Install anyway".
  const [installBlocked, setInstallBlocked] = useState('')

  // Create modal state
  const [showCreateModal, setShowCreateModal] = useState(false)
  const [newSkillName, setNewSkillName] = useState('')
  const [newSkillDesc, setNewSkillDesc] = useState('')
  const [newSkillContent, setNewSkillContent] = useState('')
  const [isCreating, setIsCreating] = useState(false)

  // Info modal state
  const [viewingSkill, setViewingSkill] = useState<SkillInfo | null>(null)

  // Reload state
  const [isReloading, setIsReloading] = useState(false)

  // Confirm modal
  const { modalProps: confirmModalProps, confirm } = useConfirmModal()

  // The slice caches the list; ResourceSync fetches it when unloaded or stale
  // and refetches it whenever skills change (any tab, a reload).
  useResource(RESOURCES.skills)

  // Toasts and modal results for this view's own actions.
  useEffect(() => {
    const cleanups = [
      // skill_list is handled by skillsSettingsSlice via the registry. We
      // only listen for the error toast here.
      onMessage('skill_list', (data: unknown) => {
        const d = data as { success: boolean; error?: string }
        if (!d.success && d.error) showToast('error', d.error)
      }),
      onMessage('skill_enable', (data: unknown) => {
        const d = data as { success: boolean; message?: string; error?: string }
        if (!d.success) {
          showToast('error', d.error || t('settings:skills.toast.enableFailed'))
        }
      }),
      onMessage('skill_disable', (data: unknown) => {
        const d = data as { success: boolean; message?: string; error?: string }
        if (!d.success) {
          showToast('error', d.error || t('settings:skills.toast.disableFailed'))
        }
      }),
      onMessage('skill_install', (data: unknown) => {
        const d = data as { success: boolean; message?: string; error?: string; blocked_by_scan?: boolean }
        setIsInstalling(false)
        if (d.success) {
          showToast('success', d.message || t('settings:skills.toast.installed'))
          setShowInstallModal(false)
          setInstallSource('')
          setInstallBlocked('')
        } else {
          const error = d.error || d.message || t('settings:skills.toast.installFailed')
          showToast('error', error)
          setInstallBlocked(d.blocked_by_scan ? error : '')
        }
      }),
      onMessage('skill_create', (data: unknown) => {
        const d = data as { success: boolean; message?: string; error?: string }
        setIsCreating(false)
        if (d.success) {
          showToast('success', d.message || t('settings:skills.toast.created'))
          setShowCreateModal(false)
          setNewSkillName('')
          setNewSkillDesc('')
          setNewSkillContent('')
        } else {
          showToast('error', d.error || d.message || t('settings:skills.toast.createFailed'))
        }
      }),
      onMessage('skill_template', (data: unknown) => {
        const d = data as { success: boolean; template?: string; error?: string }
        if (d.success && d.template) {
          setNewSkillContent(d.template)
        }
      }),
      onMessage('skill_remove', (data: unknown) => {
        const d = data as { success: boolean; message?: string; error?: string }
        if (d.success) {
          showToast('success', d.message || t('settings:skills.toast.removed'))
        } else {
          showToast('error', d.error || t('settings:skills.toast.removeFailed'))
        }
      }),
      onMessage('skill_reload', (data: unknown) => {
        const d = data as { success: boolean; message?: string; error?: string }
        setIsReloading(false)
        if (d.success) {
          showToast('success', d.message || t('settings:skills.toast.reloaded'))
        } else {
          showToast('error', d.error || t('settings:skills.toast.reloadFailed'))
        }
      }),
      onMessage('skill_info', (data: unknown) => {
        const d = data as { success: boolean; skill?: SkillInfo; error?: string }
        if (d.success && d.skill) {
          setViewingSkill(d.skill)
        } else {
          showToast('error', d.error || t('settings:skills.toast.infoFailed'))
        }
      }),
      onMessage('skill_run', (data: unknown) => {
        const d = data as { success: boolean; name?: string; error?: string }
        if (!d.success) {
          showToast('error', d.error || t('settings:skills.toast.runFailed'))
        }
      }),
    ]

    return () => cleanups.forEach(c => c())
  }, [onMessage, showToast])

  // Handlers
  const handleToggleSkill = (name: string, enabled: boolean) => {
    // System skills are always enabled and cannot be toggled off. Guard here
    // as well as disabling the control, so a stale click can never fire.
    const skill = skills.find(s => s.name === name)
    if (skill?.is_system) return
    if (enabled) {
      send('skill_enable', { name })
    } else {
      send('skill_disable', { name })
    }
    dispatch(setSkillEnabled({ name, enabled }))
  }

  const handleRemoveSkill = (name: string) => {
    confirm({
      title: t('settings:skills.removeConfirmTitle'),
      message: t('settings:skills.removeConfirmMessage', { name }),
      confirmText: t('common:actions.remove'),
      variant: 'danger',
    }, () => {
      send('skill_remove', { name })
      dispatch(removeSkill(name))
    })
  }

  const handleViewSkill = (name: string) => {
    send('skill_info', { name })
  }

  const handleRunSkill = (name: string) => {
    send('skill_run', { name })
    setViewingSkill(null)
    navigate('/chat')
  }

  const handleInstallSkill = (overrideScan = false) => {
    const source = installSource.trim()
    if (!source) {
      showToast('error', t('settings:skills.installValidation'))
      return
    }
    setInstallBlocked('')
    setIsInstalling(true)
    send('skill_install', overrideScan ? { source, override_scan: true } : { source })
  }

  const handleCreateSkill = () => {
    if (!newSkillName.trim()) {
      showToast('error', t('settings:skills.createValidation'))
      return
    }
    setIsCreating(true)
    send('skill_create', {
      name: newSkillName.trim(),
      description: newSkillDesc.trim(),
      content: newSkillContent
    })
  }

  const handleOpenCreateModal = () => {
    setShowCreateModal(true)
    setNewSkillName('')
    setNewSkillDesc('')
    setNewSkillContent('')
    send('skill_template', { name: 'my-skill', description: '' })
  }

  const handleReloadSkills = () => {
    setIsReloading(true)
    send('skill_reload')
  }

  const sortedSkills = skills
    .filter(skill => {
      if (!searchQuery) return true
      return skill.name.toLowerCase().includes(searchQuery.toLowerCase()) ||
        skill.description.toLowerCase().includes(searchQuery.toLowerCase())
    })
    .sort((a, b) => localeCompare(a.name, b.name))

  return (
    <SettingsPanel
      title={t('settings:nav.skills')}
      count={`${formatNumber(enabledSkills)} / ${formatNumber(totalSkills)}`}
      actions={
        <>
          <Button
            variant="secondary"
            onClick={handleReloadSkills}
            disabled={isReloading}
            icon={isReloading ? <Loader2 size={14} className={styles.spinning} /> : <RotateCcw size={14} />}
          >
            {t('settings:skills.reload')}
          </Button>
          <Button
            variant="secondary"
            onClick={() => setShowInstallModal(true)}
            icon={<Plus size={14} />}
          >
            {t('settings:skills.installSkill')}
          </Button>
          <Button
            variant="secondary"
            onClick={handleOpenCreateModal}
            icon={<Plus size={14} />}
          >
            {t('settings:skills.createSkill')}
          </Button>
        </>
      }
    >
      <SettingsSearch
        value={searchQuery}
        onChange={setSearchQuery}
        placeholder={t('settings:skills.search')}
      />

      <SettingsSection>
        {isLoading ? (
          <SettingsEmpty>{t('settings:skills.loading')}</SettingsEmpty>
        ) : sortedSkills.length === 0 ? (
          <SettingsEmpty>
            {searchQuery ? t('settings:skills.noMatch') : t('settings:skills.noneDiscovered')}
          </SettingsEmpty>
        ) : (
          sortedSkills.map(skill => (
            <SettingsRow
              key={skill.name}
              label={skill.name}
              tip={skill.is_system ? t('settings:skills.systemLocked') : undefined}
              muted={!skill.enabled}
            >
              <IconButton
                icon={<Wrench size={16} />}
                tooltip={t('settings:skills.viewDetails')}
                onClick={() => handleViewSkill(skill.name)}
              />
              {skill.is_system ? (
                // Keeps the icon column aligned with rows that can be removed.
                <span className={tabStyles.iconSlot} aria-hidden="true" />
              ) : (
                <IconButton
                  icon={<Trash2 size={16} />}
                  tooltip={t('settings:skills.remove')}
                  onClick={() => handleRemoveSkill(skill.name)}
                />
              )}
              <SettingsToggle
                checked={skill.enabled}
                disabled={skill.is_system}
                label={skill.name}
                onChange={(checked) => handleToggleSkill(skill.name, checked)}
              />
            </SettingsRow>
          ))
        )}
      </SettingsSection>

      {/* Install Skill Modal */}
      <Modal
        isOpen={showInstallModal}
        onClose={() => { setShowInstallModal(false); setInstallBlocked('') }}
        size="md"
        title={t('settings:skills.install.title')}
      >
        <ModalBody className={layout.inModal}>
          <SettingsSection>
            <SettingsRow
              label={t('settings:skills.install.label')}
              tip={t('settings:skills.install.hint')}
              warning={installBlocked || undefined}
            >
              <SettingsInput
                type="text"
                aria-label={t('settings:skills.install.label')}
                value={installSource}
                onChange={(e) => { setInstallSource(e.target.value); setInstallBlocked('') }}
                placeholder={t('settings:skills.install.placeholder')}
              />
            </SettingsRow>
          </SettingsSection>
        </ModalBody>
        <ModalFooter>
          <Button variant="secondary" onClick={() => { setShowInstallModal(false); setInstallBlocked('') }}>
            {t('common:actions.cancel')}
          </Button>
          {installBlocked && (
            <Button variant="secondary" onClick={() => handleInstallSkill(true)} disabled={isInstalling}>
              {t('settings:skills.install.anyway')}
            </Button>
          )}
          <Button
            variant="primary"
            onClick={() => handleInstallSkill()}
            disabled={isInstalling || !installSource.trim()}
          >
            {isInstalling ? t('common:status.installing') : t('common:actions.install')}
          </Button>
        </ModalFooter>
      </Modal>

      {/* Create Skill Modal */}
      <Modal
        isOpen={showCreateModal}
        onClose={() => setShowCreateModal(false)}
        size="md"
        title={t('settings:skills.create.title')}
      >
        <ModalBody className={layout.inModal}>
          <SettingsSection>
            <SettingsRow label={t('settings:skills.create.name')} tip={t('settings:skills.create.nameHint')}>
              <SettingsInput
                type="text"
                aria-label={t('settings:skills.create.name')}
                value={newSkillName}
                onChange={(e) => {
                  setNewSkillName(e.target.value)
                  if (e.target.value.trim()) {
                    send('skill_template', { name: e.target.value.trim(), description: newSkillDesc })
                  }
                }}
                placeholder={t('settings:skills.create.namePlaceholder')}
              />
            </SettingsRow>
            <SettingsField label={t('settings:skills.create.content')} tip={t('settings:skills.create.contentHint')}>
              <textarea
                className={layout.textarea}
                aria-label={t('settings:skills.create.content')}
                value={newSkillContent}
                onChange={(e) => setNewSkillContent(e.target.value)}
                placeholder={t('settings:skills.create.contentPlaceholder')}
                rows={16}
                spellCheck={false}
              />
            </SettingsField>
          </SettingsSection>
        </ModalBody>
        <ModalFooter>
          <Button variant="secondary" onClick={() => setShowCreateModal(false)}>
            {t('common:actions.cancel')}
          </Button>
          <Button
            variant="primary"
            onClick={handleCreateSkill}
            disabled={isCreating || !newSkillName.trim()}
          >
            {isCreating ? t('settings:skills.create.creating') : t('common:actions.create')}
          </Button>
        </ModalFooter>
      </Modal>

      {/* Skill Info Modal: what the skill does, its properties (with its
          on/off switch), then its instructions; Close and Run in the footer. */}
      <Modal
        isOpen={viewingSkill !== null}
        onClose={() => setViewingSkill(null)}
        size="md"
        title={viewingSkill?.name}
      >
        {viewingSkill && (
          <>
            <ModalBody className={layout.inModal}>
              <SettingsSection>
                <SettingsField label={t('settings:skills.info.description')}>
                  <p className={tabStyles.detailText}>
                    {viewingSkill.description || t('settings:skills.noDescription')}
                  </p>
                </SettingsField>
              </SettingsSection>
              <SettingsSection>
                <SettingsRow label={t('settings:skills.info.status')}>
                  {viewingSkill.is_system ? (
                    <span className={tabStyles.detailValue}>
                      {viewingSkill.enabled ? t('common:status.enabled') : t('common:status.disabled')}
                    </span>
                  ) : (
                    <SettingsToggle
                      label={t('settings:skills.info.status')}
                      checked={viewingSkill.enabled}
                      onChange={(checked) => {
                        handleToggleSkill(viewingSkill.name, checked)
                        setViewingSkill({ ...viewingSkill, enabled: checked })
                      }}
                    />
                  )}
                </SettingsRow>
                <SettingsRow label={t('settings:skills.info.userInvocable')}>
                  <span className={tabStyles.detailValue}>
                    {viewingSkill.user_invocable
                      ? t('settings:skills.info.userInvocableYes', { name: viewingSkill.name })
                      : t('settings:skills.info.userInvocableNo')}
                  </span>
                </SettingsRow>
                {viewingSkill.argument_hint && (
                  <SettingsRow label={t('settings:skills.info.usage')}>
                    <code className={`${tabStyles.detailValue} ${tabStyles.mono}`}>
                      /{viewingSkill.name} {viewingSkill.argument_hint}
                    </code>
                  </SettingsRow>
                )}
                {viewingSkill.action_sets && viewingSkill.action_sets.length > 0 && (
                  <SettingsRow label={t('settings:skills.info.actionSets')}>
                    <span className={tabStyles.detailValue}>{formatList(viewingSkill.action_sets)}</span>
                  </SettingsRow>
                )}
                <SettingsRow label={t('settings:skills.info.source')}>
                  <span className={`${tabStyles.detailValue} ${tabStyles.mono}`}>{viewingSkill.source}</span>
                </SettingsRow>
              </SettingsSection>
              {viewingSkill.instructions && (
                <SettingsSection>
                  <SettingsField label={t('settings:skills.info.instructions')}>
                    <pre className={`${layout.log} ${tabStyles.instructions}`}>
                      {viewingSkill.instructions.length > 1000
                        ? viewingSkill.instructions.slice(0, 1000) + '...'
                        : viewingSkill.instructions}
                    </pre>
                  </SettingsField>
                </SettingsSection>
              )}
            </ModalBody>
            <ModalFooter>
              <Button variant="secondary" onClick={() => setViewingSkill(null)}>
                {t('common:actions.close')}
              </Button>
              {viewingSkill.enabled && (
                <Button
                  variant="primary"
                  onClick={() => handleRunSkill(viewingSkill.name)}
                  icon={<Play size={14} />}
                >
                  {t('settings:skills.info.runSkill')}
                </Button>
              )}
            </ModalFooter>
          </>
        )}
      </Modal>

      {/* Confirm Modal */}
      <ConfirmModal {...confirmModalProps} />
    </SettingsPanel>
  )
}
