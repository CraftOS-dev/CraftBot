import { useNavigate } from 'react-router-dom'
import { useTranslation } from 'react-i18next'
import { AppWindow, MessageSquare, X } from 'lucide-react'
import type { ReferenceInput } from '../../types'
import { useAppSelector } from '../../store/hooks'
import styles from './References.module.css'
import { frameworkKey, frameworkRoute } from '../../features/agentApps/frameworkIdentity'

interface ReferenceChipProps {
  reference: ReferenceInput & { label: string }
  /** In the composer, before the message is sent: the chip can be removed. */
  onRemove?: () => void
  /** Inside a sent message's bubble, in the bubble's own style. Clicking it
   *  opens what it points at: the chat, or the Agent App's page. */
  inMessage?: boolean
}

export function ReferenceChip({ reference, onRemove, inMessage }: ReferenceChipProps) {
  const { t } = useTranslation('chat')
  const navigate = useNavigate()
  const frameworkApp = useAppSelector(state => state.agentApp.framework.apps.find(a => frameworkKey(a.path, a.id) === reference.targetId || state.agentApp.framework.aliases?.[reference.targetId] === frameworkKey(a.path, a.id)))
  // A chat or an app that has since been deleted has nowhere to open.
  const available = useAppSelector(state => reference.kind === 'session'
    ? reference.targetId === 'main' || state.sessions.sessions.some(s => s.id === reference.targetId)
    : !!frameworkApp)
  const Icon = reference.kind === 'session' ? MessageSquare : AppWindow

  if (inMessage) {
    const open = () => {
      if (reference.kind === 'session') {
        navigate(reference.targetId === 'main' ? '/' : `/session/${encodeURIComponent(reference.targetId)}`)
      } else if (frameworkApp) {
        navigate(frameworkRoute(frameworkApp.path, frameworkApp.id))
      }
    }
    return (
      <button
        type="button"
        className={styles.inMessage}
        disabled={!available}
        title={available ? reference.label : `${reference.label} · ${t('references.unavailable')}`}
        onClick={open}
      >
        <Icon size={13} className={styles.inMessageIcon} aria-hidden="true" /><span className={styles.inMessageText}>{reference.label}</span>
      </button>
    )
  }

  // In the composer the chip only names the reference. Opening its source
  // from here would leave the chat and drop the unsent draft's files.
  return (
    <span className={styles.chip}>
      <span className={styles.chipLabel} title={reference.label}>
        <Icon size={13} aria-hidden="true" /><span className={styles.chipText}>{reference.label}</span>
      </span>
      {onRemove && <button type="button" className={styles.chipRemove} aria-label={t('references.remove', { name: reference.label })} onClick={onRemove}><X size={13} /></button>}
    </span>
  )
}
