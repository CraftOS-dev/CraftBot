import { useEffect, useRef } from 'react'
import { useToast } from '../../contexts/ToastContext'
import { useAppDispatch, useAppSelector } from '../../store/hooks'
import { receiveFrameworkTheme } from '../../store/slices/agentAppSlice'
import { DEFAULT_CUSTOM_COLORS, type AgentAppCustomColors, type AgentAppTheme, type AgentAppThemeId } from '../../pages/AgentApp/themeCatalog'
import type { FrameworkRegistryApp } from '../../types'
import { frameworkRequest, type FrameworkAttachment } from './frameworkApi'

// Dragging in a colour picker reports every colour on the way: the app shows
// each at once, and the one it rests on is saved.
const COLOR_SETTLES_MS = 300

/** An app's theme. A choice shows in the app at once and is then saved. */
export function useAppTheme(app: FrameworkRegistryApp) {
  const dispatch = useAppDispatch()
  const { showToast } = useToast()
  const connected = useAppSelector(state => state.connection.connected)
  const saved = useRef(app.uiTheme)
  const next = useRef<AgentAppTheme | null>(null)
  const saving = useRef(false)
  const settle = useRef(0)
  const { path, id } = app
  // What a choice that cannot be saved goes back to.
  if (!next.current && !saving.current) saved.current = app.uiTheme

  const save = async () => {
    window.clearTimeout(settle.current)
    if (saving.current) return
    saving.current = true
    try {
      // One save at a time; the newest choice is the one that stays.
      while (next.current) {
        const { themeId, customColors } = next.current
        next.current = null
        const result = await frameworkRequest<FrameworkAttachment>({
          operation: 'preference', path, appId: id,
          uiTheme: { themeId, ...(themeId === 'custom' ? { customColors } : {}) },
        })
        saved.current = result.uiTheme
      }
    } catch (reason) {
      next.current = null
      dispatch(receiveFrameworkTheme({ path, id, uiTheme: saved.current }))
      showToast('error', reason instanceof Error ? reason.message : String(reason))
    } finally { saving.current = false }
  }
  // Leaving while a colour settles still saves it.
  const flush = useRef(save)
  flush.current = save
  useEffect(() => () => { if (next.current) void flush.current() }, [])

  const colors = app.uiTheme?.customColors || DEFAULT_CUSTOM_COLORS
  const choose = (theme: AgentAppTheme) => {
    next.current = theme
    dispatch(receiveFrameworkTheme({ path, id, uiTheme: theme }))
  }
  return {
    active: app.uiTheme?.themeId || 'craftbot',
    colors,
    disabled: !connected || app.status === 'missing',
    select: (themeId: AgentAppThemeId) => { choose({ themeId, customColors: colors }); void save() },
    setColor: (key: keyof AgentAppCustomColors, value: string) => {
      choose({ themeId: 'custom', customColors: { ...colors, [key]: value } })
      window.clearTimeout(settle.current)
      settle.current = window.setTimeout(() => void save(), COLOR_SETTLES_MS)
    },
  }
}
