import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Brain, Check, ChevronDown } from 'lucide-react'
import type { ReasoningChoice } from '../../types'
import { useWebSocket } from '../../contexts/WebSocketContext'
import { isDraftSession } from '../../features/agentApps/frameworkIdentity'
import { usePersistedState } from '../../hooks'
import { useAppSelector } from '../../store/hooks'
import { RESOURCES, useResource } from '../../store/resources'
import { selectReasoningOptions } from '../../store/selectors/reasoning'
import { selectSessionById } from '../../store/selectors/sessions'
import { UI_STATE } from '../../store/uiState'
import styles from './ReasoningPicker.module.css'

const CHOICE_LABEL_KEYS = {
  provider_default: 'chat:reasoning.choice.provider_default',
  off: 'chat:reasoning.choice.off',
  minimal: 'chat:reasoning.choice.minimal',
  low: 'chat:reasoning.choice.low',
  medium: 'chat:reasoning.choice.medium',
  high: 'chat:reasoning.choice.high',
  xhigh: 'chat:reasoning.choice.xhigh',
  max: 'chat:reasoning.choice.max',
} as const satisfies Record<ReasoningChoice, string>

const isReasoningChoice = (value: string): value is ReasoningChoice =>
  Object.prototype.hasOwnProperty.call(CHOICE_LABEL_KEYS, value)

interface ReasoningPickerProps {
  /** The chat this composer belongs to (a draft's id before its first message). */
  sessionId: string
  /** A narrow composer: the button shows only its icon (the level is its
   *  tooltip), so the send button keeps its place. */
  compact?: boolean
  /** A row of the "+" menu (a narrow screen): its choices open below it. */
  row?: boolean
}

/**
 * How hard the model reasons for this chat (chat input, beside "+").
 *
 * Follows the pi agent harness: each chat holds a concrete choice, and the
 * menu lists only what the model in use accepts, with the model's default
 * level marked "Default" (where every new chat starts). A real session's
 * choice is saved server-side; the draft view keeps it in UI state until its
 * first message creates the session (untouched: the default level). A stored
 * choice the model lacks shows the level actually used instead (the backend
 * clamps it the way pi does and keeps the stored choice for other models).
 *
 * A model whose reasoning is not adjustable still opens the menu, to say so.
 * The chat's context and cache readout lives in the context button.
 */
export function ReasoningPicker({ sessionId, compact = false, row = false }: ReasoningPickerProps) {
  const { t } = useTranslation(['chat', 'common'])
  const { setSessionReasoning } = useWebSocket()
  useResource(RESOURCES.reasoningOptions)
  const options = useAppSelector(selectReasoningOptions)
  const session = useAppSelector(state => selectSessionById(state, sessionId))
  const [draftChoice] = usePersistedState(UI_STATE.chat.draftReasoningEffort(sessionId))
  const [open, setOpen] = useState(false)
  const wrapRef = useRef<HTMLDivElement>(null)

  // The chat's own choice; null while it has none yet (an untouched draft,
  // or the main session before the backend has sent it).
  const stored: ReasoningChoice | null =
    isDraftSession(sessionId) ? draftChoice : (session?.reasoningEffort ?? null)

  useEffect(() => {
    // A row stays open until it or its menu is closed: closing it on a press
    // elsewhere in the menu would move the rows under the finger.
    if (!open || row) return
    const handler = (e: MouseEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(e.target as Node)) setOpen(false)
    }
    document.addEventListener('mousedown', handler)
    return () => document.removeEventListener('mousedown', handler)
  }, [open, row])

  const choiceLabel = (value: ReasoningChoice): string => t(CHOICE_LABEL_KEYS[value])

  // What a level-like value from the backend reads as: a choice, or the
  // provider deciding the amount itself.
  const levelLabel = (value: string): string =>
    isReasoningChoice(value) ? choiceLabel(value) : t('chat:reasoning.dynamic')
  const wrapClass = `${styles.wrap}${compact ? ` ${styles.compact}` : ''}${row ? ` ${styles.row}` : ''}`
  const iconSize = row ? 15 : 14

  if (!options) {
    return (
      <div className={wrapClass}>
        <button type="button" className={styles.button} disabled aria-label={t('chat:reasoning.picker')}>
          <Brain size={iconSize} />
          <span>{t('chat:reasoning.title')}</span>
        </button>
      </div>
    )
  }

  if (!options.configurable) {
    return (
      <div className={wrapClass} ref={wrapRef}>
        <button
          type="button"
          className={styles.button}
          onClick={() => setOpen(o => !o)}
          title={t('chat:reasoning.notConfigurable', { model: options.model })}
          aria-label={t('chat:reasoning.picker')}
          aria-haspopup="menu"
          aria-expanded={open}
        >
          <Brain size={iconSize} />
          <span>{t('chat:reasoning.title')}</span>
          <ChevronDown size={12} />
        </button>
        {open && (
          <div className={styles.menu} role="menu">
            <div className={styles.header}>{t('chat:reasoning.header', { model: options.model })}</div>
            <div className={styles.notice}>{t('chat:reasoning.notConfigurable', { model: options.model })}</div>
          </div>
        )}
      </div>
    )
  }

  const { defaultLevel, providerDefault } = options
  const requested: ReasoningChoice = stored ?? defaultLevel
  const effective = options.resolution[requested]
  // A choice as it takes effect on this model.
  const summary = (value: ReasoningChoice): string =>
    value === 'provider_default'
      ? t('chat:reasoning.withLevel', {
        choice: choiceLabel('provider_default'),
        level: levelLabel(providerDefault),
      })
      : choiceLabel(value)
  // The row marked as current: the requested choice, or what it resolves to
  // when the model does not offer it.
  const marked = options.choices.includes(requested) ? requested : effective
  // Only a level the model lacks is clamped; provider_default on a model
  // whose default is no reasoning simply IS off.
  const clamped = !options.choices.includes(requested) && requested !== 'provider_default'

  return (
    <div className={wrapClass} ref={wrapRef}>
      <button
        type="button"
        className={styles.button}
        onClick={() => setOpen(o => !o)}
        title={compact ? summary(effective) : t('chat:reasoning.picker')}
        aria-label={t('chat:reasoning.picker')}
        aria-haspopup="menu"
        aria-expanded={open}
      >
        <Brain size={iconSize} />
        {row && <span>{t('chat:reasoning.title')}</span>}
        <span className={row ? styles.rowValue : undefined}>{summary(effective)}</span>
        <ChevronDown size={12} />
      </button>
      {open && (
        <div className={styles.menu} role="menu">
          <div className={styles.header}>{t('chat:reasoning.header', { model: options.model })}</div>
          {options.choices.map(value => (
            <button
              key={value}
              type="button"
              role="menuitemradio"
              aria-checked={value === marked}
              className={`${styles.item}${value === marked ? ` ${styles.itemActive}` : ''}`}
              onClick={() => {
                setSessionReasoning(sessionId, value)
                setOpen(false)
              }}
            >
              <span className={styles.check}>{value === marked && <Check size={13} />}</span>
              <span className={styles.itemLabel}>{choiceLabel(value)}</span>
              {value === defaultLevel && (
                <span className={styles.itemDetail}>{t('chat:reasoning.defaultTag')}</span>
              )}
              {value === 'provider_default' && (
                <span className={styles.itemDetail}>{levelLabel(providerDefault)}</span>
              )}
            </button>
          ))}
          {clamped && (
            <div className={styles.note}>
              {t('chat:reasoning.clamped', { requested: choiceLabel(requested), effective: summary(effective) })}
            </div>
          )}
        </div>
      )}
    </div>
  )
}
