import { useEffect, useState, type KeyboardEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { X } from 'lucide-react'
import { Button, IconButton } from '../../components/ui'
import { useToast } from '../../contexts/ToastContext'
import { changeDesktopMascot, useDesktopMascot, type MascotSize, type MascotSpeaks } from '../../features/desktopMascot/state'
import { useAppSelector } from '../../store/hooks'
import { selectConnected } from '../../store/selectors/connection'
import { SettingsRow, SettingsSelect, SettingsToggle, settingsLayoutStyles as layout } from './SettingsLayout'

const REASONS = ['no_screen', 'wayland', 'no_program', 'download', 'start', 'ended'] as const

/** The mascot on the desktop: on or off, and how it behaves there. */
export function DesktopMascotRows() {
  const { t } = useTranslation(['settings', 'desktop', 'common'])
  const { showToast } = useToast()
  const mascot = useDesktopMascot()
  const notSaved = !!mascot?.saveFailed
  useEffect(() => { if (notSaved) showToast('error', t('common:status.saveFailed')) }, [notSaved, showToast, t])
  const connected = useAppSelector(selectConnected)
  if (!mascot) return null
  const reason = REASONS.find(name => name === mascot.reason)
  const failed = mascot.status === 'failed' && reason ? t(`general.desktop.failed.${reason}`) : undefined
  return <>
    <SettingsRow label={t('general.desktop.show')} warning={failed}>
      {mascot.on && mascot.status === 'starting' && <span className={layout.meta}>{t('general.desktop.starting')}</span>}
      {/* One that failed is still on: CraftBot tries again at its next start,
          until the user turns it off. */}
      <SettingsToggle label={t('general.desktop.show')} checked={mascot.on} disabled={!connected} onChange={on => changeDesktopMascot({ on })} />
    </SettingsRow>
    {mascot.on && mascot.status !== 'failed' && <>
      <SettingsRow label={t('general.desktop.size')}>
        <SettingsSelect aria-label={t('general.desktop.size')} value={mascot.size} disabled={!connected} onChange={event => changeDesktopMascot({ size: event.target.value as MascotSize })}>
          <option value="small">{t('desktop:settings.small')}</option>
          <option value="medium">{t('desktop:settings.medium')}</option>
          <option value="large">{t('desktop:settings.large')}</option>
        </SettingsSelect>
      </SettingsRow>
      <SettingsRow label={t('general.desktop.speaks')}>
        <SettingsSelect aria-label={t('general.desktop.speaks')} value={mascot.speaks} disabled={!connected} onChange={event => changeDesktopMascot({ speaks: event.target.value as MascotSpeaks })}>
          <option value="need">{t('general.desktop.speaksNeed')}</option>
          <option value="done">{t('general.desktop.speaksDone')}</option>
          <option value="news">{t('general.desktop.speaksNews')}</option>
        </SettingsSelect>
      </SettingsRow>
      <SettingsRow label={t('general.desktop.walks')}>
        <SettingsToggle label={t('general.desktop.walks')} checked={mascot.walks} disabled={!connected} onChange={walks => changeDesktopMascot({ walks })} />
      </SettingsRow>
      <SettingsRow label={t('general.desktop.fullScreen')}>
        <SettingsToggle label={t('general.desktop.fullScreen')} checked={mascot.hideInFullScreen} disabled={!connected} onChange={hideInFullScreen => changeDesktopMascot({ hideInFullScreen })} />
      </SettingsRow>
      <SettingsRow label={t('general.desktop.private')}>
        <SettingsToggle label={t('general.desktop.private')} checked={mascot.private} disabled={!connected} onChange={isPrivate => changeDesktopMascot({ private: isPrivate })} />
      </SettingsRow>
      <SettingsRow label={t('general.desktop.shortcut')} warning={mascot.shortcut && !mascot.shortcutFree ? t('general.desktop.shortcutTaken') : undefined}>
        <ShortcutField value={mascot.shortcut} disabled={!connected} onChange={shortcut => changeDesktopMascot({ shortcut })} />
      </SettingsRow>
    </>}
  </>
}

/** The keys pressed, as CraftBot keeps them; null while only Ctrl, Alt, …
 *  are down, or for a key that cannot be in a shortcut. */
function shortcutOf(event: Pick<KeyboardEvent, 'ctrlKey' | 'altKey' | 'shiftKey' | 'metaKey' | 'code'>): string | null {
  const key = /^Key([A-Z])$/.exec(event.code)?.[1] ?? /^Digit(\d)$/.exec(event.code)?.[1]
    ?? (/^F([1-9]|1[0-2])$/.test(event.code) || event.code === 'Space' ? event.code : null)
  const held = [event.ctrlKey && 'Ctrl', event.altKey && 'Alt', event.shiftKey && 'Shift', event.metaKey && 'Super'].filter(Boolean)
  // Shift alone would take a letter from every text box.
  return key && held.some(name => name !== 'Shift') ? [...held, key].join('+') : null
}

function ShortcutField({ value, disabled, onChange }: { value: string; disabled: boolean; onChange: (shortcut: string) => void }) {
  const { t } = useTranslation('settings')
  const [listens, setListens] = useState(false)
  return <>
    {value && <IconButton icon={<X size={14} />} variant="ghost" size="sm" disabled={disabled} tooltip={t('general.desktop.noShortcut')} aria-label={t('general.desktop.noShortcut')} onClick={() => onChange('')} />}
    <Button variant="secondary" disabled={disabled} aria-pressed={listens} onClick={() => setListens(true)} onBlur={() => setListens(false)}
      onKeyDown={event => {
        if (!listens) return
        event.preventDefault()
        event.stopPropagation()
        if (event.key === 'Escape') { setListens(false); return }
        const shortcut = shortcutOf(event)
        if (!shortcut) return
        setListens(false)
        onChange(shortcut)
      }}>
      {listens ? t('general.desktop.pressKeys') : value ? value.replace(/\+/g, ' + ') : t('general.desktop.noShortcut')}
    </Button>
  </>
}
