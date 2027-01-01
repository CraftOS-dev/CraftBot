import { useCallback, useEffect, useLayoutEffect, useRef } from 'react'
import { useTranslation } from 'react-i18next'
import { isOriginal, type MascotColors } from '@mascot'
import { useToast } from '../../contexts/ToastContext'
import { onInboundMessage } from '../../store/socket/socketMiddleware'
import { getSocketClient } from '../../store/socket/socketInstance'
import { chooseMascotColors, dropMascotChoice, mascotColors, useShownMascotColors } from './colorStore'
import { applyMascotColors } from './pageColors'

/** Keeps the page's mascots in the chosen colors (mounted once, in App). */
export function MascotColorsOnPage() {
  const colors = useShownMascotColors()
  useLayoutEffect(() => applyMascotColors(colors), [colors])
  return null
}

// Dragging in the color window sends a color many times a second: every
// mascot follows at once, and the last one is saved.
const SETTLES_MS = 400

/** The mascot's colors, and a way to change them. One that could not be saved
 *  goes back. */
export function useMascotColors(): { colors: MascotColors; choose: (part: Partial<MascotColors>) => void } {
  const { t } = useTranslation('common')
  const { showToast } = useToast()
  const colors = useShownMascotColors()
  const timer = useRef<number>()
  // How many saves of this view wait for their reply.
  const saving = useRef(0)

  const save = useCallback(() => {
    window.clearTimeout(timer.current)
    timer.current = undefined
    saving.current++
    const next = mascotColors()
    getSocketClient().send('settings_update', { settings: { mascotColors: isOriginal(next) ? null : next } })
  }, [])

  useEffect(() => {
    const stop = onInboundMessage(message => {
      if (message.type !== 'settings_update' || !saving.current) return
      const reply = message.data as { success?: boolean; settings?: object }
      if (reply.success && !(reply.settings && 'mascotColors' in reply.settings)) return
      saving.current--
      if (reply.success || timer.current !== undefined) return
      dropMascotChoice()
      showToast('error', t('status.saveFailed'))
    })
    return () => {
      stop()
      // Leaving while a color settles still saves it.
      if (timer.current !== undefined) save()
    }
  }, [save, showToast, t])

  const choose = useCallback((part: Partial<MascotColors>) => {
    chooseMascotColors(part)
    window.clearTimeout(timer.current)
    timer.current = window.setTimeout(save, SETTLES_MS)
  }, [save])

  return { colors, choose }
}
