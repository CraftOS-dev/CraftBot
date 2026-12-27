/**
 * Settings > Phone, as the browser's tab: phone access on or off, the QR code
 * and code that connect a phone, the connected phones, and an address of the
 * user's own. Strings are the browser's own (settings:phone.*).
 */
import { useEffect, useRef, useState } from 'react'
import { Box, Text } from 'ink'
import { useTranslation } from 'react-i18next'
import { send, useAppSelector } from '../../../state/hooks'
import { RESOURCES, useResource } from '../../../../../browser/frontend/src/store/resources'
import type { PhoneDevice, PhonePairing } from '../../../../../browser/frontend/src/store/slices/phoneSlice'
import { ink, paint } from '../../../theme/theme'
import { wrap } from '../../../text/width'
import { useTab, useTabKeys } from '../tabContext'
import { FormView, useForm, type FormRow } from '../coreForm'
import { useFlash, useInbound } from '../coreHooks'
import { halfBlockLines, qrFootprint } from '../connectQr'

const QUIET = 2

export function PhoneTab() {
  const { t, i18n } = useTranslation('settings')
  const { t: tc } = useTranslation('common')
  const { active, width, height } = useTab()
  const form = useForm()
  const [flash, say] = useFlash()
  useResource(RESOURCES.phone)
  const phone = useAppSelector(s => s.phone)
  const [pairing, setPairing] = useState<PhonePairing | null>(null)
  // The phones there were when the code came: a new one used it.
  const known = useRef<Set<string>>(new Set())

  useInbound('phone_pair', data => {
    const reply = data as PhonePairing & { success: boolean; error?: string }
    if (!reply.success) return say(reply.error ?? '', 'error', 8000)
    known.current = new Set(phone.devices.map(device => device.id))
    setPairing(reply)
  })
  useInbound(['phone_set_enabled', 'phone_set_address'], data => {
    const reply = data as { success: boolean; error?: string }
    if (!reply.success) say(reply.error ?? tc('status.saveFailed'), 'error', 8000)
  })

  const connected = pairing ? phone.devices.find(device => !known.current.has(device.id)) : undefined
  useEffect(() => {
    if (!connected) return
    setPairing(null)
    say(t('phone.connect.connected', { name: connected.name }), 'success')
  }, [connected, say, t])
  useEffect(() => {
    if (!pairing) return
    const timer = setTimeout(() => setPairing(null), Math.max(0, pairing.expiresAt * 1000 - Date.now()))
    return () => clearTimeout(timer)
  }, [pairing])

  const remove = (device: PhoneDevice) =>
    form.confirm(`${t('phone.devices.removeTitle', { name: device.name })} ${t('phone.devices.removeMessage')}`, () =>
      send('phone_remove', { id: device.id }),
    )
  const time = (seconds: number) =>
    new Intl.DateTimeFormat(i18n.language, { dateStyle: 'medium', timeStyle: 'short' }).format(new Date(seconds * 1000))

  const rows: FormRow[] = [
    {
      kind: 'toggle',
      id: 'enabled',
      label: t('phone.access.label'),
      value: phone.enabled,
      disabled: !phone.hasLoaded,
      onChange: enabled => send('phone_set_enabled', { enabled }),
      detail: phone.status === 'starting' ? t('phone.access.starting') : undefined,
    },
    { kind: 'note', text: t('phone.access.tip') },
  ]
  if (phone.status === 'error') {
    rows.push({ kind: 'note', id: 'error', text: t('phone.access.failed', { error: phone.error }), tone: 'error' })
  }
  if (phone.enabled) {
    rows.push({ kind: 'heading', text: t('phone.devices.title') })
    if (phone.devices.length === 0) rows.push({ kind: 'note', text: t('phone.devices.empty') })
    for (const device of phone.devices) {
      rows.push({
        kind: 'action',
        id: `device:${device.id}`,
        label: device.name,
        detail: `${t('phone.devices.lastUsed', { time: time(device.seenAt) })} · ${t(device.notifications ? 'phone.notifications.on' : 'phone.notifications.off')}`,
        hints: [{ keys: 'Enter', label: tc('actions.remove') }],
        onRun: () => remove(device),
      })
    }
    rows.push({ kind: 'action', id: 'connect', label: t('phone.connect.title'), disabled: phone.status !== 'on', onRun: () => send('phone_pair') })
    rows.push({ kind: 'heading', text: t('phone.advanced') })
    rows.push({
      kind: 'text',
      id: 'address',
      label: t('phone.address.label'),
      value: phone.ownAddress,
      placeholder: 'https://craftbot.example.com',
      onSubmit: address => send('phone_set_address', { address }),
    })
    rows.push({ kind: 'note', text: t('phone.address.tip', { target: `http://127.0.0.1:${phone.port}` }) })
  }

  useTabKeys((input, key) => {
    if (!pairing) return form.handleKey(rows, input, key)
    if (key.escape || key.return) setPairing(null)
    return true
  })

  if (pairing) return <Pairing pairing={pairing} width={width} height={height} />
  return <FormView form={form} rows={rows} width={width} height={height} active={active} flash={flash} />
}

function Pairing({ pairing, width, height }: { pairing: PhonePairing; width: number; height: number }) {
  const { t } = useTranslation('settings')
  const text = [
    ...wrap(t('phone.connect.manual', { url: pairing.url }), width - 1),
    pairing.code,
    ...wrap(t('phone.connect.expires'), width - 1),
  ]
  const matrix = pairing.qr.map(row => [...row].map(dark => dark === '1'))
  const size = qrFootprint(matrix.length, QUIET)
  // Too small a terminal still has the address and the code.
  const fits = size.rows + text.length + 1 <= height && size.columns < width
  const color = paint.level > 0
  return (
    <Box flexDirection="column">
      {fits && <Text bold color={ink.brand}>{t('phone.connect.scan')}</Text>}
      {fits && halfBlockLines(matrix, QUIET, !color).map((line, i) =>
        color ? <Text key={i} color="#000000" backgroundColor="#FFFFFF">{line}</Text> : <Text key={i}>{line}</Text>,
      )}
      {text.map((line, i) => (
        <Text key={`text-${i}`} bold={line === pairing.code} color={line === pairing.code ? undefined : ink.muted}>{line}</Text>
      ))}
    </Box>
  )
}
