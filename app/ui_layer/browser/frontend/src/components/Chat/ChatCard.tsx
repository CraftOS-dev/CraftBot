import { useEffect, useId, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router-dom'
import { AlertTriangle, Check, ExternalLink } from 'lucide-react'
import { Button, MarkdownContent } from '../ui'
import { IntegrationIcon } from '../integrations/IntegrationIcon'
import { usePersistedState } from '../../hooks'
import { useToast } from '../../contexts/ToastContext'
import { getSocketClient } from '../../store/socket/socketInstance'
import { UI_STATE } from '../../store/uiState'
import type { CardButton, CardPart, ChatCard as Card, FieldPart } from '../../types'
import { CardChart } from './CardChart'
import styles from './ChatCard.module.css'

const NUMBER = /^[-−+]?\p{Sc}?\s?[\d.,]*\d\s?(%|\p{Sc})?$/u

function Table({ columns, rows }: { columns: string[]; rows: string[][] }) {
  // The first column names its row, also when the name is a number (a year).
  const numeric = columns.map((_, i) => i > 0 && rows.every(row => !row[i] || NUMBER.test(row[i])) && rows.some(row => row[i]))
  return (
    <div className={styles.tableBox} tabIndex={0}>
      <table className={styles.table}>
        <thead>
          <tr>{columns.map((name, i) => <th key={i} scope="col" className={numeric[i] ? styles.right : undefined}>{name}</th>)}</tr>
        </thead>
        <tbody>
          {rows.map((row, n) => (
            <tr key={n}>{row.map((cell, i) => <td key={i} className={numeric[i] ? styles.right : undefined}>{cell}</td>)}</tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function Field({ part, value, locked, onChange }: {
  part: FieldPart
  value: string
  locked: boolean
  onChange: (value: string) => void
}) {
  const { t } = useTranslation('chat')
  const id = useId()
  const shared = {
    id,
    value,
    disabled: locked,
    placeholder: part.placeholder,
    onChange: (event: { target: { value: string } }) => onChange(event.target.value),
  }
  return (
    <div className={`${styles.field} ${part.kind === 'long' ? styles.long : ''}`}>
      <label htmlFor={id}>{part.label}</label>
      {part.kind === 'long' ? (
        <textarea {...shared} rows={Math.min(12, Math.max(3, value.split('\n').reduce((n, line) => n + 1 + Math.floor(line.length / 70), 0)))} />
      ) : part.kind === 'choice' ? (
        <select {...shared}>
          <option value="" disabled>{t('card.choose')}</option>
          {part.options.map(option => <option key={option}>{option}</option>)}
        </select>
      ) : (
        // A number is typed as text: a number input drops what it cannot read.
        <input
          {...shared}
          type={part.kind === 'date' || part.kind === 'time' ? part.kind : 'text'}
          inputMode={part.kind === 'number' ? 'decimal' : undefined}
          autoComplete="off"
        />
      )}
    </div>
  )
}

function Part({ part }: { part: Exclude<CardPart, FieldPart> }) {
  switch (part.type) {
    case 'text':
      return <div className={styles.text}><MarkdownContent content={part.text} /></div>
    case 'numbers':
      return (
        <dl className={styles.numbers}>
          {part.items.map((item, i) => (
            <div key={i} className={styles.number}>
              <dt>{item.label}</dt>
              <dd className={styles.value}>{item.value}</dd>
              {item.note && <dd className={styles.note}>{item.note}</dd>}
            </div>
          ))}
        </dl>
      )
    case 'chart':
      return <CardChart part={part} />
    case 'table':
      return <Table columns={part.columns} rows={part.rows} />
  }
}

/** What an action button does, in CraftBot's words (app/chat_cards.py): the
 *  action, the account, and every value it sends that is not a field above. */
function Does({ button, named }: { button: Extract<CardButton, { type: 'action' }>; named: boolean }) {
  const { t } = useTranslation('chat')
  return (
    <div className={styles.does}>
      <div className={styles.doesHead}>
        <IntegrationIcon id={button.integration} size={16} />
        <span>
          {named && <strong>{button.label}: </strong>}
          {button.account
            ? t('card.runsAs', { action: button.runs, account: button.account })
            : button.runs}
        </span>
      </div>
      {button.sends.length > 0 && (
        <dl className={styles.sends}>
          {button.sends.map((row, i) => (
            <div key={i}>
              <dt>{row.label}</dt>
              <dd>{row.value}</dd>
            </div>
          ))}
        </dl>
      )}
    </div>
  )
}

function ConnectButton({ button }: { button: Extract<CardButton, { type: 'connect' }> }) {
  const navigate = useNavigate()
  return (
    <Button
      size="sm"
      icon={<IntegrationIcon id={button.integration} size={14} />}
      onClick={() => navigate(`/settings?tab=integrations&connect=${encodeURIComponent(button.integration)}`)}
    >
      {button.label}
    </Button>
  )
}

/**
 * A card the agent composed (send_message's card), under its message bubble.
 *
 * The backend owns the card: it checked it, it says what each button sends
 * and it holds what became of it, so every window and every fork of the chat
 * shows the same. This component draws it, keeps what the user types
 * (per card, so it survives leaving the chat) and reports presses.
 */
export function ChatCard({ card, sessionId }: { card: Card; sessionId: string }) {
  const { t } = useTranslation('chat')
  const { showToast } = useToast()
  const [draft, setDraft] = usePersistedState(UI_STATE.chat.cardDraft(card.id))
  // Between a press and the backend's answer to it, which is always the card.
  const [pressed, setPressed] = useState(false)
  const pressedRef = useRef(false)
  useEffect(() => {
    pressedRef.current = false
    setPressed(false)
  }, [card])

  const { status, error, button: ran, values } = card.state
  const over = status === 'running' || status === 'done' || status === 'discarded'
  const locked = over || pressed
  const acts = card.buttons.filter((b): b is Extract<CardButton, { type: 'action' }> => b.type === 'action')
  const fieldValue = (part: FieldPart) => (over ? undefined : draft[part.name]) ?? values[part.name] ?? part.value

  const press = (button: number | null) => {
    if (locked || pressedRef.current) return
    const filled = Object.fromEntries(
      card.parts.filter((p): p is FieldPart => p.type === 'field').map(p => [p.name, fieldValue(p)]),
    )
    // Not queued for a reconnect: a press is for the card as it is now.
    if (getSocketClient().sendNow('chat_card_press', { sessionId, cardId: card.id, button, values: filled })) {
      pressedRef.current = true
      setPressed(true)
    } else {
      showToast('error', t('card.notConnected'))
    }
  }

  const reply = ran !== null && card.buttons[ran].type === 'reply'
  const notice = status === 'unknown'
    ? t('card.unknown', { reason: error })
    : status === 'failed'
      ? t('card.failed', { reason: error })
      : status === 'done' ? '' : error
  const ended = status === 'running'
    ? t('card.running')
    : status === 'done'
      ? t(reply ? 'card.answered' : 'card.done')
      : status === 'discarded' ? t('card.discarded') : ''

  return (
    <section className={styles.card} aria-label={card.title || t('card.aria')}>
      {card.title && <h3 className={styles.title}>{card.title}</h3>}
      {card.parts.map((part, i) => part.type === 'field' ? (
        <Field
          key={part.name}
          part={part}
          value={fieldValue(part)}
          locked={locked}
          onChange={value => setDraft(prev => ({ ...prev, [part.name]: value }))}
        />
      ) : <Part key={i} part={part} />)}
      {acts.map((button, i) => <Does key={i} button={button} named={card.buttons.length > 1} />)}
      {notice && (
        <p className={status === 'unknown' ? styles.warning : styles.error} role="alert">
          <AlertTriangle size={14} aria-hidden="true" />
          <span>{notice}</span>
        </p>
      )}
      {status === 'done' && error && <p className={styles.note}>{error}</p>}
      {card.buttons.length > 0 && (
        <div className={styles.footer}>
          <span className={styles.status} role="status">
            {status === 'done' && <Check size={14} aria-hidden="true" />}
            {ended}
          </span>
          {card.buttons.map((button, i) => button.type === 'link' ? (
            <a key={i} className={styles.link} href={button.url} title={button.url} target="_blank" rel="noopener noreferrer">
              {button.label} <span>{button.host}</span>
              <ExternalLink size={12} aria-hidden="true" />
            </a>
          ) : button.type === 'connect' ? <ConnectButton key={i} button={button} /> : !over && (
            <Button
              key={i}
              size="sm"
              variant={i === card.buttons.findIndex(b => b.type !== 'link') ? 'primary' : 'secondary'}
              disabled={locked}
              onClick={() => press(i)}
            >
              {ran === i && status !== 'open' ? t('card.again', { label: button.label }) : button.label}
            </Button>
          ))}
          {acts.length > 0 && !over && (
            <Button size="sm" variant="ghost" disabled={locked} onClick={() => press(null)}>{t('card.discard')}</Button>
          )}
        </div>
      )}
    </section>
  )
}
