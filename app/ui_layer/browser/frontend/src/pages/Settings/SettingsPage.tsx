import { useEffect, useRef } from 'react'
import { useLocation } from 'react-router-dom'
import { useTranslation } from 'react-i18next'
import styles from './SettingsPage.module.css'
import { tourAnchorProps, useTourEnvAction, type TourAnchorId } from '../../tour'
import { usePersistedState, useScrollRestoration } from '../../hooks'
import { UI_STATE } from '../../store/uiState'
import { MobileBar } from '../../components/layout/MobileBar'
import { useNarrowScreen } from '../../features/agentApps/appSplit'
import { SettingsCategory, categories } from './types'

// Settings tabs the guided tour highlights individually.
const TAB_TOUR_ANCHORS: Partial<Record<SettingsCategory, TourAnchorId>> = {
  proactive: 'settings-proactive',
  skills: 'settings-skills',
  integrations: 'settings-integrations',
}
import { GeneralSettings } from './GeneralSettings'
import { ProactiveSettings } from './ProactiveSettings'
import { MemorySettings } from './MemorySettings'
import { ModelSettings } from './ModelSettings'
import { MCPSettings } from './MCPSettings'
import { SkillsSettings } from './SkillsSettings'
import { IntegrationsSettings } from './IntegrationsSettings'
import { AgentAppSettings } from './AgentAppSettings'
import { CredentialsSettings } from './CredentialsSettings'
import { SecuritySettings } from './SecuritySettings'
import { PhoneSettings } from './PhoneSettings'
import { StatisticsSettings } from './StatisticsSettings'

export function SettingsPage() {
  const { t } = useTranslation(['settings', 'common'])
  const [savedCategory, setActiveCategory] = usePersistedState(UI_STATE.settings.activeCategory)
  const location = useLocation()
  useEffect(() => {
    const tab = new URLSearchParams(location.search).get('tab')
    if (categories.some(category => category.id === tab)) setActiveCategory(tab as SettingsCategory)
  }, [location.search, setActiveCategory])
  // A remembered tab that no longer exists falls back to General.
  const activeCategory: SettingsCategory = categories.some(c => c.id === savedCategory)
    ? savedCategory
    : 'general'

  // The page itself is the scroll container; each tab keeps its own offset.
  const pageRef = useRef<HTMLDivElement>(null)
  useScrollRestoration(UI_STATE.settings.scrollTop(activeCategory), pageRef)

  // A narrow screen shows the tabs as icons in the top bar; the open one
  // stays in sight.
  const narrow = useNarrowScreen()
  const activeTabRef = useRef<HTMLButtonElement>(null)
  useEffect(() => {
    if (narrow) activeTabRef.current?.scrollIntoView({ block: 'nearest', inline: 'center' })
  }, [narrow, activeCategory])

  // Let the guided tour open a specific tab so its panel is shown, not just its
  // rail button highlighted.
  useTourEnvAction('openSettingsTab', (arg) => {
    if (arg && categories.some(c => c.id === arg)) {
      setActiveCategory(arg as SettingsCategory)
    }
  })

  const renderSettingsContent = () => {
    switch (activeCategory) {
      case 'general':
        return <GeneralSettings />
      case 'proactive':
        return <ProactiveSettings />
      case 'memory':
        return <MemorySettings />
      case 'model':
        return <ModelSettings />
      case 'mcps':
        return <MCPSettings />
      case 'skills':
        return <SkillsSettings />
      case 'integrations':
        return <IntegrationsSettings />
      case 'credentials':
        return <CredentialsSettings />
      case 'security':
        return <SecuritySettings />
      case 'phone':
        return <PhoneSettings />
      case 'agent_app':
        return <AgentAppSettings />
      case 'statistics':
        return <StatisticsSettings />
      default:
        return null
    }
  }

  const tabs = (
    <div className={styles.categoryList} {...tourAnchorProps('settings-categories')}>
      {categories.map(cat => {
        const tourAnchor = TAB_TOUR_ANCHORS[cat.id]
        const active = activeCategory === cat.id
        const label = t(`settings:nav.${cat.id}`)
        return (
          <button
            key={cat.id}
            ref={active ? activeTabRef : undefined}
            className={`${styles.categoryItem} ${active ? styles.active : ''}`}
            onClick={() => setActiveCategory(cat.id)}
            {...(narrow ? { 'aria-label': label, title: label } : {})}
            {...(tourAnchor ? tourAnchorProps(tourAnchor) : {})}
          >
            <span className={styles.categoryIcon}>{cat.icon}</span>
            {!narrow && <span className={styles.categoryLabel}>{label}</span>}
          </button>
        )
      })}
    </div>
  )

  return (
    <div ref={pageRef} className={styles.settingsPage}>
      {/* Category rail — sits flush against the content, no separate
          background/border. Compact icon + label, no description/chevron. */}
      {narrow ? <MobileBar><nav className={styles.barTabs}>{tabs}</nav></MobileBar> : <nav className={styles.sidebar}>{tabs}</nav>}

      {/* Content */}
      <div className={styles.content}>
        {renderSettingsContent()}
      </div>
    </div>
  )
}
