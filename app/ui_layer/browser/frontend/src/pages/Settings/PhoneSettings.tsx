import { useEffect, useMemo, useRef, useState } from 'react'
import { Bell, BellOff, Loader2, Smartphone, Trash2 } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Button, ConfirmModal, IconButton, Modal, ModalBody } from '../../components/ui'
import { useToast } from '../../contexts/ToastContext'
import { useConfirmModal, useServerDraft } from '../../hooks'
import { formatDateTime } from '../../i18n/format'
import { useAppSelector } from '../../store/hooks'
import { RESOURCES, useResource } from '../../store/resources'
import type { PhoneDevice, PhonePairing } from '../../store/slices/phoneSlice'
import { phoneId } from '../../utils/connection'
import {
  SettingsEmpty,
  SettingsInput,
  SettingsPanel,
  SettingsRow,
  SettingsSection,
  SettingsToggle,
} from './SettingsLayout'
import { useSettingsWebSocket } from './useSettingsWebSocket'
import styles from './PhoneSettings.module.css'

/** Settings > Phone. On a phone it holds only what belongs to that phone. */
export function PhoneSettings() {
  useResource(RESOURCES.phone)
  return phoneId ? <ThisPhone id={phoneId} /> : <PhoneAccess />
}

function QrCode({ rows }: { rows: string[] }) {
  const path = useMemo(() => rows.flatMap((row, y) =>
    [...row].map((dark, x) => (dark === '1' ? `M${x} ${y}h1v1h-1z` : ''))).join(''), [rows])
  return (
    <svg viewBox={`0 0 ${rows.length} ${rows.length}`} shapeRendering="crispEdges" aria-hidden>
      <path d={path} fill="#000" />
    </svg>
  )
}

/** Shows a code until a phone has used it. */
function ConnectPhone({ devices, onClose }: { devices: PhoneDevice[]; onClose: () => void }) {
  const { t } = useTranslation(['settings', 'common'])
  const { showToast } = useToast()
  const { send, onMessage } = useSettingsWebSocket()
  const [pairing, setPairing] = useState<PhonePairing | null>(null)
  const [error, setError] = useState('')
  const known = useRef(new Set(devices.map(device => device.id)))

  useEffect(() => {
    const stop = onMessage('phone_pair', data => {
      const reply = data as PhonePairing & { success: boolean; error?: string }
      setPairing(reply.success ? reply : null)
      setError(reply.success ? '' : reply.error ?? '')
    })
    send('phone_pair')
    return stop
  }, [onMessage, send])

  // The code ran out while the dialog is open: show the next one.
  useEffect(() => {
    if (!pairing) return
    const timer = window.setTimeout(() => send('phone_pair'), Math.max(0, pairing.expiresAt * 1000 - Date.now()))
    return () => window.clearTimeout(timer)
  }, [pairing, send])

  const connected = devices.find(device => !known.current.has(device.id))
  useEffect(() => {
    if (!connected) return
    showToast('success', t('settings:phone.connect.connected', { name: connected.name }))
    onClose()
  }, [connected, onClose, showToast, t])

  return (
    <Modal isOpen onClose={onClose} title={t('settings:phone.connect.title')}>
      <ModalBody>
        <div className={styles.pairing}>
          <p>{t('settings:phone.connect.scan')}</p>
          <div className={styles.qr}>{pairing && <QrCode rows={pairing.qr} />}</div>
          {error ? <p className={styles.problem} role="alert">{error}</p> : (
            <>
              <p>{t('settings:phone.connect.manual', { url: pairing?.url ?? '' })}</p>
              <span className={styles.code}>{pairing?.code ?? '\u00a0'}</span>
              <p>{t('settings:phone.connect.expires')}</p>
            </>
          )}
        </div>
      </ModalBody>
    </Modal>
  )
}

function PhoneAccess() {
  const { t } = useTranslation(['settings', 'common'])
  const { send, onMessage } = useSettingsWebSocket()
  const { showToast } = useToast()
  const phone = useAppSelector(state => state.phone)
  const { modalProps, confirm } = useConfirmModal()
  const [connecting, setConnecting] = useState(false)
  const [advanced, setAdvanced] = useState(false)
  const address = useServerDraft(phone.ownAddress)
  const { reset: settleAddress } = address

  useEffect(() => {
    const failed = (data: unknown) => {
      const { success, error } = data as { success: boolean; error?: string }
      if (!success) showToast('error', error ?? t('common:status.saveFailed'))
      return !success
    }
    const stops = [
      onMessage('phone_set_enabled', failed),
      onMessage('phone_set_address', data => { if (!failed(data)) settleAddress() }),
    ]
    return () => stops.forEach(stop => stop())
  }, [onMessage, settleAddress, showToast, t])

  const saveAddress = () => {
    if (address.isDirty) send('phone_set_address', { address: address.value })
  }

  const remove = (device: PhoneDevice) => confirm({
    title: t('settings:phone.devices.removeTitle', { name: device.name }),
    message: t('settings:phone.devices.removeMessage'),
    confirmText: t('common:actions.remove'),
    variant: 'danger',
  }, () => send('phone_remove', { id: device.id }))

  return (
    <SettingsPanel title={t('settings:phone.title')}>
      <SettingsSection>
        <SettingsRow
          label={t('settings:phone.access.label')}
          tip={t('settings:phone.access.tip')}
          warning={phone.status === 'error' ? t('settings:phone.access.failed', { error: phone.error }) : undefined}
        >
          {phone.status === 'starting' && (
            <Loader2 size={16} className={styles.spinning} aria-label={t('settings:phone.access.starting')} />
          )}
          <SettingsToggle
            label={t('settings:phone.access.label')}
            checked={phone.enabled}
            disabled={!phone.hasLoaded}
            onChange={enabled => send('phone_set_enabled', { enabled })}
          />
        </SettingsRow>
      </SettingsSection>

      {phone.enabled && (
        <>
          <SettingsSection
            title={t('settings:phone.devices.title')}
            actions={
              <Button
                variant="secondary"
                size="sm"
                icon={<Smartphone size={14} />}
                disabled={phone.status !== 'on'}
                onClick={() => setConnecting(true)}
              >
                {t('settings:phone.connect.title')}
              </Button>
            }
          >
            {phone.devices.length === 0 && <SettingsEmpty>{t('settings:phone.devices.empty')}</SettingsEmpty>}
            {phone.devices.map(device => (
              <SettingsRow key={device.id} label={device.name} icon={<Smartphone size={16} />}>
                <span className={styles.meta}>
                  {t('settings:phone.devices.lastUsed', { time: formatDateTime(device.seenAt * 1000) })}
                </span>
                {device.notifications
                  ? <Bell size={16} className={styles.meta} role="img" aria-label={t('settings:phone.notifications.on')} />
                  : <BellOff size={16} className={styles.meta} role="img" aria-label={t('settings:phone.notifications.off')} />}
                <IconButton
                  icon={<Trash2 size={16} />}
                  tooltip={t('common:actions.remove')}
                  onClick={() => remove(device)}
                />
              </SettingsRow>
            ))}
          </SettingsSection>

          <SettingsSection
            title={t('settings:phone.advanced')}
            collapsed={!advanced}
            onToggle={() => setAdvanced(open => !open)}
          >
            <SettingsRow
              label={t('settings:phone.address.label')}
              tip={t('settings:phone.address.tip', { target: `http://127.0.0.1:${phone.port}` })}
            >
              <SettingsInput
                type="url"
                aria-label={t('settings:phone.address.label')}
                placeholder="https://craftbot.example.com"
                value={address.value}
                onChange={event => address.set(event.target.value)}
                onBlur={saveAddress}
                onKeyDown={event => { if (event.key === 'Enter') saveAddress() }}
              />
            </SettingsRow>
          </SettingsSection>
        </>
      )}

      {connecting && phone.status === 'on' && (
        <ConnectPhone devices={phone.devices} onClose={() => setConnecting(false)} />
      )}
      <ConfirmModal {...modalProps} />
    </SettingsPanel>
  )
}

function ThisPhone({ id }: { id: string }) {
  const { t } = useTranslation(['settings', 'common'])
  const { send } = useSettingsWebSocket()
  const { showToast } = useToast()
  const device = useAppSelector(state => state.phone.devices.find(entry => entry.id === id))
  const { modalProps, confirm } = useConfirmModal()

  const test = async () => {
    const reply = await fetch('/phone/test', { method: 'POST' }).catch(() => null)
    if (!reply?.ok) showToast('error', t('settings:phone.notifications.testFailed'))
  }

  const disconnect = () => confirm({
    title: t('settings:phone.disconnect.title'),
    message: t('settings:phone.devices.removeMessage'),
    confirmText: t('settings:phone.disconnect.button'),
    variant: 'danger',
  }, () => {
    send('phone_remove', { id })
    window.setTimeout(() => window.location.assign('/phone/pair'), 500)
  })

  return (
    <SettingsPanel title={t('settings:phone.title')}>
      <SettingsSection>
        <SettingsRow label={t('settings:phone.notifications.label')} tip={t('settings:phone.notifications.tip')}>
          {device?.notifications ? (
            <Button variant="secondary" size="sm" icon={<Bell size={14} />} onClick={() => void test()}>
              {t('settings:phone.notifications.test')}
            </Button>
          ) : (
            <Button variant="primary" size="sm" icon={<Bell size={14} />} onClick={() => window.location.assign('/phone/welcome')}>
              {t('settings:phone.notifications.turnOn')}
            </Button>
          )}
        </SettingsRow>
        <SettingsRow label={t('settings:phone.disconnect.label')}>
          <Button variant="secondary" size="sm" onClick={disconnect}>{t('settings:phone.disconnect.button')}</Button>
        </SettingsRow>
      </SettingsSection>
      <ConfirmModal {...modalProps} />
    </SettingsPanel>
  )
}
