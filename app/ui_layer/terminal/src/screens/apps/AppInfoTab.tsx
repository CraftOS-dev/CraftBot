/**
 * An Agent App's Info: what it is for, its versions, where it runs, its
 * safety check, who can use it and where it came from, read from the host as
 * the browser's Info tab reads them (useAppInfo).
 *
 *   j/k  scroll    x  run the safety check    u  update the adapter
 */
import { useState } from 'react'
import { Box, Text, type Key } from 'ink'
import { useTranslation } from 'react-i18next'
import { useAppInfo } from '../../../../browser/frontend/src/features/agentApps/panel/useAppInfo'
import { infoLines, type AppInfo, type InfoLine, type Translate } from '../../apps/appInfo'
import { errorText, frameworkRequest, type RegistryApp } from '../../apps/framework'
import { useAppDispatch, useAppSelector } from '../../state/hooks'
import { pushToast } from '../../state/tuiSlice'
import { padEnd, truncate, width as cells, wrap } from '../../text/width'
import { glyphs, ink } from '../../theme/theme'
import type { KeyHint } from '../../ui/Frame'
import { formatBytes } from './AppSettingsPanel'

/** The framework's own work on an app can take many minutes. */
const LONG_REQUEST_MS = 1_250_000
const LABEL_COLS = 26

const NO_APP = { path: '', id: '', name: '', status: 'missing' } as unknown as RegistryApp

export interface AppInfoPanel {
  key: (input: string, key: Key) => boolean
  hints: KeyHint[]
  info: ReturnType<typeof useAppInfo>
  busy: 'check' | 'adapter' | null
  error: string
  top: number
}

/** The state and the keys of the Info tab. Nothing is read until it is `shown`. */
export function useAppInfoPanel(app: RegistryApp | undefined, shown: boolean): AppInfoPanel {
  const { t } = useTranslation('agentapp')
  const dispatch = useAppDispatch()
  const connected = useAppSelector(s => s.connection.connected)
  const info = useAppInfo(app ?? NO_APP, shown && !!app, shown)
  const [busy, setBusy] = useState<AppInfoPanel['busy']>(null)
  const [error, setError] = useState('')
  const [top, setTop] = useState(0)

  const run = (what: 'check' | 'adapter', operation: string, done: (result: unknown) => void) => {
    if (!app || busy || !connected) return
    setBusy(what)
    setError('')
    frameworkRequest({ operation, path: app.path, appId: app.id }, LONG_REQUEST_MS)
      .then(done)
      .catch(reason => setError(errorText(reason)))
      .finally(() => setBusy(null))
  }
  const canCheck = !!app && !app.connection && app.status !== 'missing' && !info.loadingLive
  const canUpdate = !!info.info.adapterUpdate

  return {
    info,
    busy,
    error,
    top,
    hints: [
      ...(canCheck ? [{ keys: 'x', label: busy === 'check' ? t('check.checking') : t(info.info.check ? 'check.again' : 'check.run') }] : []),
      ...(canUpdate ? [{ keys: 'u', label: busy === 'adapter' ? t('info.updating') : t('info.updateTo', { version: info.info.adapterUpdate }) }] : []),
    ],
    key: (input, key) => {
      if (key.upArrow || input === 'k') setTop(value => Math.max(0, value - 1))
      else if (key.downArrow || input === 'j') setTop(value => value + 1)
      else if (key.pageUp) setTop(value => Math.max(0, value - 10))
      else if (key.pageDown) setTop(value => value + 10)
      else if (input === 'x' && canCheck) {
        run('check', 'check', result => info.setLive({ check: result as AppInfo['check'] }))
      } else if (input === 'u' && canUpdate) {
        run('adapter', 'update_adapter', () => {
          dispatch(pushToast(t('info.adapterUpdated'), 'success'))
          info.setLive({ adapterUpdate: null })
          info.reload()
        })
      } else if (input === 'r') info.reload()
      else return false
      return true
    },
  }
}

interface Row {
  text: string
  tone?: 'heading' | 'muted' | 'error' | 'success'
  value?: string
  note?: string
}

/** The lines laid out to the width: long texts wrap, a blank line opens each section. */
function layout(lines: InfoLine[], columns: number): Row[] {
  const g = glyphs()
  const rows: Row[] = []
  for (const line of lines) {
    if (line.kind === 'heading') {
      if (rows.length) rows.push({ text: '' })
      rows.push({ text: line.text, tone: 'heading' })
    } else if (line.kind === 'text') {
      for (const part of wrap(line.text, columns - 2)) rows.push({ text: `  ${part}` })
    } else if (line.kind === 'step') {
      const mark = line.state === 'passed' ? g.done : line.state === 'failed' ? g.failed : g.pending
      rows.push({ text: `  ${mark} ${line.text}`, tone: line.state === 'passed' ? 'success' : line.state === 'failed' ? 'error' : 'muted' })
      if (line.detail) for (const part of wrap(line.detail, columns - 6)) rows.push({ text: `      ${part}`, tone: 'muted' })
    } else rows.push({ text: line.label, value: line.value, note: line.note })
  }
  return rows
}

export function AppInfoTab({ app, panel, columns, rows }: { app: RegistryApp; panel: AppInfoPanel; columns: number; rows: number }) {
  const { t } = useTranslation(['agentapp', 'settings', 'common', 'appsView'])
  const { info, busy } = panel
  const g = glyphs()
  if (app.status === 'missing') return <Text color={ink.muted}>{t('appsView:missing')}</Text>
  const problem = panel.error || info.error
  const lines = infoLines(t as unknown as Translate, app, info.info, { checking: busy === 'check', bytes: formatBytes, keys: { check: 'x', update: 'u' } })
  const all = layout(lines, columns)
  const height = Math.max(1, rows - (problem ? 1 : 0) - (info.loading || info.loadingLive ? 1 : 0))
  const top = Math.min(panel.top, Math.max(0, all.length - height))
  return (
    <Box flexDirection="column">
      {problem ? <Text color={ink.error}>{truncate(`${g.failed} ${problem}`, columns)}</Text> : null}
      {all.slice(top, top + height).map((row, i) => {
        if (row.value === undefined && row.note === undefined) {
          const color = row.tone === 'heading' ? ink.brand : row.tone === 'error' ? ink.error : row.tone === 'muted' ? ink.muted : undefined
          return <Text key={i} bold={row.tone === 'heading'} color={color}>{truncate(row.text, columns) || ' '}</Text>
        }
        const label = row.value ? padEnd(truncate(row.text, LABEL_COLS), LABEL_COLS) : row.text
        const room = Math.max(4, columns - 2 - cells(label) - (row.note ? cells(row.note) + 2 : 0))
        return (
          <Text key={i} wrap="truncate-end">
            {'  '}
            <Text color={row.value ? ink.muted : undefined}>{label}</Text>
            {truncate(row.value ?? '', room)}
            {row.note ? <Text color={ink.info}>{`  ${row.note}`}</Text> : null}
          </Text>
        )
      })}
      {info.loading || info.loadingLive ? <Text color={ink.muted}>{`${g.running} ${t('appsView:loading')}`}</Text> : null}
    </Box>
  )
}
