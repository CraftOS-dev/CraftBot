import { useId, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { ArrowDown, ArrowUp, Check, Mail, X } from 'lucide-react'
import { Button } from '../ui'
import { usePersistedState } from '../../hooks'
import { UI_STATE } from '../../store/uiState'
import { Chart, Connect, EventForm, Form, Issue, Links, Mascot, Message, Table } from './ChatCardParts'
import type { CardAnswer, ChatCardContent, ComparisonCard, EmailCard, NumbersCard } from '../../types'
import styles from './ChatCard.module.css'

function Numbers({ data }: { data: NumbersCard }) {
  return <dl className={styles.numbers}>
    {data.items.map((item, index) => (
      <div key={index} className={styles.number}>
        <dt>{item.label}</dt>
        <dd className={styles.value}>{item.value}</dd>
        {(item.note || item.trend) && <dd className={styles.note}>
          {item.trend === 'up' && <ArrowUp size={12} aria-hidden="true" />}
          {item.trend === 'down' && <ArrowDown size={12} aria-hidden="true" />}
          {item.note}
        </dd>}
      </div>
    ))}
  </dl>
}

function Comparison({ data, onChoose }: { data: ComparisonCard; onChoose?: (option: string) => void }) {
  const { t } = useTranslation('chat')
  const [chosen, setChosen] = useState<number | null>(null)
  const column = (index: number) => (index === data.pick ? styles.pick : undefined)
  return <>
    <div className={styles.scroll}>
      {/* A narrow chat scrolls the columns instead of squashing them. */}
      <table className={styles.table} style={{ minWidth: 100 + data.options.length * 120 }}>
        <thead>
          <tr>
            <td />
            {data.options.map((option, index) => (
              <th key={option} scope="col" className={column(index)}>
                {index === data.pick && <span className={styles.badge}>{t('card.bestFit')}</span>}
                <span className={styles.option}>{option}</span>
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {data.rows.map((row, rowIndex) => (
            <tr key={rowIndex}>
              <th scope="row">{row.label}</th>
              {row.values.map((value, index) => (
                <td key={index} className={`${column(index) ?? ''} ${row.best.includes(index) ? styles.best : ''}`}>
                  {typeof value === 'boolean'
                    ? <span className={styles.flag}>
                        {value ? <Check size={14} className={styles.yes} aria-hidden="true" /> : <X size={14} aria-hidden="true" />}
                        {value ? t('card.yes') : t('card.no')}
                      </span>
                    : value}
                </td>
              ))}
            </tr>
          ))}
          {onChoose && <tr>
            <td />
            {data.options.map((option, index) => (
              <td key={option} className={column(index)}>
                <Button
                  size="sm"
                  fullWidth
                  variant={index === data.pick ? 'primary' : 'secondary'}
                  disabled={chosen !== null}
                  aria-label={`${t('card.choose')} ${option}`}
                  onClick={() => { setChosen(index); onChoose(option) }}
                >
                  {chosen === index ? t('card.chosen') : t('card.choose')}
                </Button>
              </td>
            ))}
          </tr>}
        </tbody>
      </table>
    </div>
    {data.reason && <p className={styles.reason}>{data.reason}</p>}
  </>
}

function Email({ id, data, onEmail }: { id: string; data: EmailCard; onEmail?: (id: string, answer: CardAnswer) => void }) {
  const { t } = useTranslation('chat')
  const field = useId()
  // Kept outside the component: a row unmounts when it scrolls out of view.
  const [draft, setDraft] = usePersistedState(UI_STATE.chat.cardDraft(id))
  const [problem, setProblem] = useState('')
  const editable = !!onEmail && (data.status === 'open' || data.status === 'failed')
  const email = { to: data.to, subject: data.subject, body: data.body, ...(editable ? draft : null) }
  const edit = (change: Partial<typeof email>) => { setProblem(''); setDraft({ ...email, ...change }) }
  const send = () => {
    const addresses = email.to.split(',').map(a => a.trim()).filter(Boolean)
    if (!addresses.length || !addresses.every(a => /^[^\s@,;<>]+@[^\s@,;<>]+\.[^\s@,;<>]+$/.test(a))) {
      setProblem(t('card.email.badAddress'))
    } else if (!email.subject.trim() && !email.body.trim()) {
      setProblem(t('card.email.empty'))
    } else {
      onEmail?.(id, { decision: 'send', values: email })
    }
  }
  const error = problem || (data.status === 'failed' ? data.error : '')
  return <div className={styles.email}>
    <div className={styles.emailHead}>
      <Mail size={16} aria-hidden="true" />
      <span className={styles.option}>{t('card.email.name')}</span>
      <span className={`${styles.badge} ${data.status === 'sent' ? '' : styles.quiet}`} role="status">
        {t(`card.email.status.${data.status}`)}
      </span>
    </div>
    <div className={styles.field}>
      <label htmlFor={`${field}-to`}>{t('approval.email.to')}</label>
      <input id={`${field}-to`} type="text" inputMode="email" autoComplete="off" value={email.to} readOnly={!editable}
        placeholder="name@example.com" onChange={event => edit({ to: event.target.value })} />
    </div>
    <div className={styles.field}>
      <label htmlFor={`${field}-subject`}>{t('approval.email.subject')}</label>
      <input id={`${field}-subject`} type="text" autoComplete="off" value={email.subject} readOnly={!editable}
        onChange={event => edit({ subject: event.target.value })} />
    </div>
    <textarea className={styles.message} aria-label={t('card.email.message')} rows={7} value={email.body} readOnly={!editable}
      placeholder={editable ? t('card.email.message') : undefined} onChange={event => edit({ body: event.target.value })} />
    <p className={styles.error} role="alert">{error}</p>
    {editable && <div className={styles.buttons}>
      <Button size="sm" variant="secondary" onClick={() => onEmail?.(id, { decision: 'discard' })}>{t('approval.email.discard')}</Button>
      <Button size="sm" variant="primary" onClick={send}>{t('approval.email.send')}</Button>
    </div>}
  </div>
}

/** A ready-made card under an agent message (the show_card action). The agent
 *  sends only the data; how a card looks is decided here. */
export function ChatCard({ id, card, onChoose, onAnswer, onSay }: {
  id: string
  card: ChatCardContent
  onChoose?: (option: string) => void
  onAnswer?: (id: string, answer: CardAnswer) => void
  onSay?: (text: string) => void
}) {
  return <section className={styles.card} aria-label={card.data.title || undefined}>
    {card.data.title && card.type !== 'issue' && <h4 className={styles.title}>{card.data.title}</h4>}
    {card.type === 'numbers' && <Numbers data={card.data} />}
    {card.type === 'comparison' && <Comparison data={card.data} onChoose={onChoose} />}
    {card.type === 'email' && <Email id={id} data={card.data} onEmail={onAnswer} />}
    {card.type === 'chart' && <Chart data={card.data} />}
    {card.type === 'table' && <Table data={card.data} />}
    {card.type === 'links' && <Links data={card.data} />}
    {card.type === 'issue' && <Issue data={card.data} />}
    {card.type === 'form' && <Form id={id} data={card.data} onSay={onSay} />}
    {card.type === 'connect' && <Connect data={card.data} />}
    {card.type === 'event' && <EventForm id={id} data={card.data} onAnswer={onAnswer} />}
    {card.type === 'message' && <Message id={id} data={card.data} onSay={onSay} />}
    {card.type === 'mascot' && <Mascot data={card.data} />}
  </section>
}
