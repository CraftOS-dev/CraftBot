import { useEffect, useState } from 'react'
import { ChevronDown, Palette } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Button } from '../../components/ui/Button'
import { SettingsBlock, SettingsRow } from '../../pages/Settings/SettingsLayout'
import { PRESET_THEMES, ThemeMiniPreview, type AgentAppCustomColors } from '../../pages/AgentApp/themeCatalog'
import type { FrameworkRegistryApp } from '../../types'
import { useAppTheme } from './useAppTheme'
import styles from './AppSettings.module.css'

const COLORS = [
  { key: 'bg', label: 'agentapp:themeModal.colorBackground' },
  { key: 'surface', label: 'agentapp:themeModal.colorSurface' },
  { key: 'text', label: 'agentapp:themeModal.colorText' },
  { key: 'accent', label: 'agentapp:themeModal.colorAccent' },
] as const satisfies readonly { key: keyof AgentAppCustomColors; label: string }[]

/** The app's theme: one row with its name, which opens the themes below it. */
export function AppThemePicker({ app, openRequest }: {
  app: FrameworkRegistryApp
  /** Opens the themes each time it changes to a new value. */
  openRequest?: string
}) {
  const { t } = useTranslation(['agentapp'])
  const { active, colors, disabled, select, setColor } = useAppTheme(app)
  const [open, setOpen] = useState(!!openRequest)
  useEffect(() => { if (openRequest) setOpen(true) }, [openRequest])
  const preset = PRESET_THEMES.find(theme => theme.id === active)
  const tile = (selected: boolean) => `${styles.tile} ${selected ? styles.tileOn : ''}`
  return <>
    <SettingsRow label={t('agentapp:page.theme')}>
      <Button variant="secondary" aria-expanded={open} onClick={() => setOpen(value => !value)}
        icon={<ChevronDown size={14} className={`${styles.chevron} ${open ? styles.chevronUp : ''}`} />} iconPosition="right">
        {preset ? t(preset.labelKey) : t('agentapp:themeModal.custom')}
      </Button>
    </SettingsRow>
    {open && <SettingsBlock>
      <div className={styles.tiles}>
        {PRESET_THEMES.map(theme => (
          <button key={theme.id} type="button" className={tile(active === theme.id)} aria-pressed={active === theme.id}
            disabled={disabled} title={t(theme.descriptionKey)} onClick={() => select(theme.id)}>
            <ThemeMiniPreview style={theme.id} swatches={theme.swatches} />
            <span className={styles.tileName}>{t(theme.labelKey)}</span>
          </button>
        ))}
        <button type="button" className={tile(active === 'custom')} aria-pressed={active === 'custom'} disabled={disabled} onClick={() => select('custom')}>
          <span className={styles.customPreview} aria-hidden="true"><Palette size={18} /></span>
          <span className={styles.tileName}>{t('agentapp:themeModal.custom')}</span>
        </button>
      </div>
      {active === 'custom' && <div className={styles.colors}>
        {COLORS.map(({ key, label }) => (
          <label key={key} className={styles.color}>
            <input type="color" className={styles.swatch} disabled={disabled} value={colors[key]} onChange={event => setColor(key, event.target.value)} />
            <span>{t(label)}</span>
          </label>
        ))}
      </div>}
    </SettingsBlock>}
  </>
}
