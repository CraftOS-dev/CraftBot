import { useId, useMemo, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router-dom'
import { ArrowDown, ArrowUp, CalendarDays, Check, Copy, ExternalLink, Globe, MessageCircle, Megaphone } from 'lucide-react'
import { CraftBotMascot } from '@mascot'
import { Button } from '../ui'
import { IntegrationIcon } from '../integrations/IntegrationIcon'
import { usePersistedState } from '../../hooks'
import { UI_STATE } from '../../store/uiState'
import type {
  CardAnswer, ChartCard, ConnectCard, EventCard, FormCard, IssueCard, LinksCard, MascotCard, MessageCard, TableCard,
} from '../../types'
import styles from './ChatCard.module.css'

const readable = (id: string) => id.split('_').map(word => word[0]?.toUpperCase() + word.slice(1)).join(' ')

/** Round axis steps (1, 2, 2.5 or 5 times a power of ten) that hold the data. */
function axisTicks(values: number[]): number[] {
  const high = Math.max(0, ...values), low = Math.min(0, ...values)
  const rough = (high - low || 1) / 4
  const power = 10 ** Math.floor(Math.log10(rough))
  const step = [1, 2, 2.5, 5, 10].map(n => n * power).find(n => n >= rough * 0.999)!
  const first = Math.floor(low / step + 1e-9), last = Math.ceil(high / step - 1e-9)
  return Array.from({ length: last - first + 1 }, (_, i) => (first + i) * step)
}

/** One series, so one colour. Up to six points carry their value; more would
 *  crowd, so then only the highest and lowest do. Pointing at a column, or the
 *  arrow keys, shows its value and the change from the one before. */
export function Chart({ data }: { data: ChartCard }) {
  const { t, i18n } = useTranslation('chat')
  const [active, setActive] = useState<number | null>(null)
  const { labels, values } = data
  const count = labels.length
  const language = data.prefix === '₹' ? 'en-IN' : i18n.language
  const format = (value: number, options: Intl.NumberFormatOptions = { maximumFractionDigits: 2 }) =>
    `${value < 0 ? '−' : ''}${data.prefix}${new Intl.NumberFormat(language, options).format(Math.abs(value))}${data.suffix}`
  const ticks = axisTicks(values)
  const long = ticks.some(tick => Math.abs(tick) >= 100000)
  const tickText = (tick: number) => format(tick, long ? { notation: 'compact', maximumFractionDigits: 1 } : undefined)

  const width = 600, height = 250
  const left = 14 + Math.max(...ticks.map(tick => tickText(tick).length)) * 7 + (data.y_label ? 6 : 0)
  const top = data.y_label ? 40 : 22, bottom = data.x_label ? 48 : 28
  const high = ticks[ticks.length - 1], low = ticks[0]
  const y = (value: number) => top + (high - value) / (high - low) * (height - top - bottom)
  const step = (width - left) / count
  const x = (index: number) => left + step * (index + 0.5)
  const bar = Math.min(56, step * 0.62)
  const room = Math.max(3, Math.floor(step / 7))
  const cut = (label: string) => label.length > room ? `${label.slice(0, room - 1)}…` : label
  const best = values.indexOf(Math.max(...values)), worst = values.indexOf(Math.min(...values))
  // A low point's value goes under it, where the line does not pass.
  const under = (i: number) => data.kind === 'line'
    ? (i > 0 || i < count - 1) && (values[i - 1] ?? Infinity) > values[i] && (values[i + 1] ?? Infinity) > values[i] && y(values[i]) + 20 < y(low)
    : values[i] < 0
  const points = values.map((value, i) => `${x(i)},${y(value)}`)
  const change = active !== null && active > 0 && values[active - 1] !== 0
    ? (values[active] - values[active - 1]) / Math.abs(values[active - 1]) : null
  const summary = labels.map((label, i) => `${label}: ${format(values[i])}`).join(', ')
  const move = (by: number) => setActive(now => now === null ? 0 : Math.min(count - 1, Math.max(0, now + by)))

  return <div className={styles.chartBox}>
    <svg className={styles.chart} viewBox={`0 0 ${width} ${height}`} role="img" aria-label={summary} tabIndex={0}
      onMouseLeave={() => setActive(null)} onBlur={() => setActive(null)}
      onKeyDown={event => {
        if (event.key === 'ArrowRight' || event.key === 'ArrowLeft') { event.preventDefault(); move(event.key === 'ArrowRight' ? 1 : -1) }
        if (event.key === 'Escape') setActive(null)
      }}>
      {data.y_label && <text x="0" y="14" className={styles.axisLabel}>{data.y_label}</text>}
      {ticks.map(tick => <g key={tick}>
        <line x1={left} x2={width} y1={y(tick)} y2={y(tick)} className={tick === 0 ? styles.axis : styles.grid} />
        <text x={left - 8} y={y(tick) + 4} textAnchor="end" className={styles.axisLabel}>{tickText(tick)}</text>
      </g>)}
      {active !== null && <rect x={left + step * active} y={top} width={step} height={height - top - bottom} className={styles.activeColumn} />}
      {data.kind === 'line' && <>
        <polygon points={`${x(0)},${y(0)} ${points.join(' ')} ${x(count - 1)},${y(0)}`} className={styles.area} />
        <polyline points={points.join(' ')} className={styles.line} />
      </>}
      {values.map((value, i) => <g key={i}>
        {data.kind === 'bar'
          ? <rect x={x(i) - bar / 2} y={Math.min(y(value), y(0))} width={bar} height={Math.max(1, Math.abs(y(value) - y(0)))} rx="4" className={styles.mark} />
          : <circle cx={x(i)} cy={y(value)} r={active === i ? 6 : 4.5} className={styles.dot} />}
        {(count <= 6 || i === best || i === worst) && (
          <text x={x(i)} y={under(i) ? y(value) + 20 : y(value) - 10} textAnchor="middle" className={styles.valueLabel}>{format(value)}</text>
        )}
        <text x={x(i)} y={height - bottom + 19} textAnchor="middle" className={styles.axisLabel}>{cut(labels[i])}</text>
        <rect x={left + step * i} y="0" width={step} height={height} fill="transparent" onMouseEnter={() => setActive(i)} />
      </g>)}
      {data.x_label && <text x={left + (width - left) / 2} y={height - 5} textAnchor="middle" className={styles.axisLabel}>{data.x_label}</text>}
    </svg>
    {active !== null && (
      <div className={styles.tip} role="status" style={{ left: `${Math.min(86, Math.max(14, x(active) / width * 100))}%` }}>
        <span className={styles.muted}>{labels[active]}</span>
        <span className={styles.option}>{format(values[active])}</span>
        {change !== null && <span className={styles.muted}>
          {t('card.chart.change', {
            change: new Intl.NumberFormat(language, { style: 'percent', maximumFractionDigits: 0, signDisplay: 'exceptZero' }).format(change),
            before: labels[active - 1],
          })}
        </span>}
      </div>
    )}
  </div>
}

export function Table({ data }: { data: TableCard }) {
  const { i18n } = useTranslation('chat')
  const [sort, setSort] = useState<{ column: number; down: boolean } | null>(null)
  const rows = useMemo(() => {
    if (!sort) return data.rows
    const order = new Intl.Collator(i18n.language, { numeric: true })
    return [...data.rows].sort((a, b) => {
      const p = a[sort.column], q = b[sort.column]
      const result = typeof p === 'number' && typeof q === 'number' ? p - q : order.compare(String(p), String(q))
      return sort.down ? -result : result
    })
  }, [data.rows, sort, i18n.language])
  const numeric = (column: number) => data.rows.every(row => typeof row[column] === 'number')
  return <div className={styles.scroll}>
    <table className={`${styles.table} ${styles.plain}`} style={{ minWidth: data.columns.length * 100 }}>
      <thead><tr>
        {data.columns.map((name, column) => (
          <th key={column} scope="col" className={numeric(column) ? styles.number_ : undefined}
            aria-sort={sort?.column === column ? (sort.down ? 'descending' : 'ascending') : undefined}>
            <button type="button" className={styles.sort} onClick={() => setSort(s => ({ column, down: s?.column === column ? !s.down : numeric(column) }))}>
              {name}
              {sort?.column === column && (sort.down ? <ArrowDown size={12} aria-hidden="true" /> : <ArrowUp size={12} aria-hidden="true" />)}
            </button>
          </th>
        ))}
      </tr></thead>
      <tbody>
        {rows.map((row, index) => <tr key={index}>
          {row.map((value, column) => (
            <td key={column} className={numeric(column) ? styles.number_ : undefined}>
              {typeof value === 'number' ? value.toLocaleString(i18n.language) : value}
            </td>
          ))}
        </tr>)}
      </tbody>
    </table>
  </div>
}

const host = (url: string) => { try { return new URL(url).hostname.replace(/^www\./, '') } catch { return url } }

export function Links({ data }: { data: LinksCard }) {
  return <ul className={styles.links}>
    {data.items.map((item, index) => <li key={index}>
      <a href={item.url} target="_blank" rel="noopener noreferrer">
        <Globe size={16} aria-hidden="true" />
        <span className={styles.grow}>
          <span className={styles.option}>{item.title}</span>
          <span className={styles.muted}>{host(item.url)}{item.note && ` · ${item.note}`}</span>
        </span>
        <ExternalLink size={14} aria-hidden="true" />
      </a>
    </li>)}
  </ul>
}

export function Issue({ data }: { data: IssueCard }) {
  const { t } = useTranslation('chat')
  return <div className={styles.row}>
    <span className={styles.logo}><IntegrationIcon id={data.app} size={20} /></span>
    <span className={styles.grow}>
      <span className={styles.option}>{data.title}</span>
      <span className={styles.muted}>{[data.key, data.note].filter(Boolean).join(' · ')}</span>
    </span>
    <span className={`${styles.badge} ${styles.flat} ${data.state === 'open' || data.state === 'done' ? '' : styles.quiet}`}>{t(`card.issue.${data.state}`)}</span>
    <Button size="sm" variant="secondary" icon={<ExternalLink size={13} />} onClick={() => window.open(data.url, '_blank', 'noopener,noreferrer')}>{t('card.open')}</Button>
  </div>
}

export function Connect({ data }: { data: ConnectCard }) {
  const { t } = useTranslation('chat')
  const navigate = useNavigate()
  return <div className={styles.row}>
    <span className={styles.logo}><IntegrationIcon id={data.app} size={22} /></span>
    <span className={styles.grow}>
      <span className={styles.option}>{readable(data.app)}</span>
      <span className={styles.muted}>{data.reason}</span>
    </span>
    <Button size="sm" variant="primary" onClick={() => navigate(`/settings?tab=integrations&connect=${encodeURIComponent(data.app)}`)}>{t('card.connect')}</Button>
  </div>
}

function Head({ icon, name, status, good }: { icon: ReactNode; name: string; status?: string; good?: boolean }) {
  return <div className={styles.emailHead}>
    {icon}
    <span className={styles.option}>{name}</span>
    {status && <span className={`${styles.badge} ${good ? '' : styles.quiet}`} role="status">{status}</span>}
  </div>
}

/** Details the agent needs, sent back as one ordinary message. */
export function Form({ id, data, onSay }: { id: string; data: FormCard; onSay?: (text: string) => void }) {
  const { t } = useTranslation('chat')
  const field = useId()
  const [draft, setDraft] = usePersistedState(UI_STATE.chat.cardDraft(id))
  const [answered, setAnswered] = usePersistedState(UI_STATE.chat.cardAnswered(id))
  const [problem, setProblem] = useState('')
  const locked = answered || !onSay
  const value = (f: FormCard['fields'][number]) => draft?.[f.label] ?? f.value
  const submit = () => {
    const missing = data.fields.find(f => !value(f).trim())
    if (missing) { setProblem(t('card.form.missing', { field: missing.label })); return }
    setAnswered(true)
    onSay?.(data.fields.map(f => `${f.label}: ${value(f).trim()}`).join('\n'))
  }
  return <form className={styles.form} noValidate onSubmit={event => { event.preventDefault(); if (!locked) submit() }}>
    {data.fields.map((f, index) => {
      const props = {
        id: `${field}-${index}`, value: value(f), disabled: locked,
        onChange: (event: { target: { value: string } }) => { setProblem(''); setDraft({ ...draft, [f.label]: event.target.value }) },
      }
      return <div key={f.label} className={styles.formField}>
        <label htmlFor={props.id}>{f.label}</label>
        {f.kind === 'select'
          ? <select {...props}><option value="" disabled>{t('card.choose')}</option>{f.options.map(o => <option key={o}>{o}</option>)}</select>
          : <input {...props} type={f.kind} autoComplete="off" />}
      </div>
    })}
    <p className={styles.error} role="alert">{problem}</p>
    <div className={styles.buttons}>
      <Button size="sm" type="submit" disabled={locked}>{answered ? t('card.form.sent') : t('card.form.submit')}</Button>
    </div>
  </form>
}

export function EventForm({ id, data, onAnswer }: { id: string; data: EventCard; onAnswer?: (id: string, answer: CardAnswer) => void }) {
  const { t } = useTranslation('chat')
  const field = useId()
  const [draft, setDraft] = usePersistedState(UI_STATE.chat.cardDraft(id))
  const [problem, setProblem] = useState('')
  const editable = !!onAnswer && (data.status === 'open' || data.status === 'failed')
  const values: Record<string, string> = {
    name: data.name, date: data.date, start: data.start, end: data.end, people: data.people, ...(editable ? draft : null),
  }
  const input = (name: string, type = 'text', placeholder?: string) => (
    <input id={`${field}-${name}`} type={type} value={values[name]} readOnly={!editable} autoComplete="off" placeholder={placeholder}
      onChange={event => { setProblem(''); setDraft({ ...values, [name]: event.target.value }) }} />
  )
  const send = () => {
    if (!values.name.trim()) setProblem(t('card.event.noName'))
    else if (!values.date || !values.start || !values.end) setProblem(t('card.event.noTime'))
    else onAnswer?.(id, { decision: 'send', values })
  }
  return <div className={styles.email}>
    <Head icon={<CalendarDays size={16} aria-hidden="true" />} name={t('card.event.title')}
      status={t(data.status === 'sent' ? 'card.event.added' : data.status === 'failed' ? 'card.event.notAdded' : `card.email.status.${data.status}`)} good={data.status === 'sent'} />
    <div className={styles.field}><label htmlFor={`${field}-name`}>{t('card.event.name')}</label>{input('name')}</div>
    <div className={styles.field}><label htmlFor={`${field}-date`}>{t('card.event.date')}</label>{input('date', 'date')}</div>
    <div className={styles.field}>
      <label htmlFor={`${field}-start`}>{t('card.event.start')}</label>{input('start', 'time')}
      <label htmlFor={`${field}-end`}>{t('card.event.end')}</label>{input('end', 'time')}
    </div>
    <div className={styles.field}><label htmlFor={`${field}-people`}>{t('card.event.people')}</label>{input('people', 'text', 'name@example.com')}</div>
    {editable && values.people.trim() && <p className={styles.reason}>{t('card.event.invites')}</p>}
    <p className={styles.error} role="alert">{problem || (data.status === 'failed' ? data.error : '')}</p>
    {editable && <div className={styles.buttons}>
      <Button size="sm" variant="secondary" onClick={() => onAnswer?.(id, { decision: 'discard' })}>{t('approval.email.discard')}</Button>
      <Button size="sm" onClick={send}>{t('card.event.add')}</Button>
    </div>}
  </div>
}

/** A chat message or a public post: edited here, then handed to the agent,
 *  which has the sending action of every platform. */
export function Message({ id, data, onSay }: { id: string; data: MessageCard; onSay?: (text: string) => void }) {
  const { t } = useTranslation('chat')
  const field = useId()
  const [draft, setDraft] = usePersistedState(UI_STATE.chat.cardDraft(id))
  const [answered, setAnswered] = usePersistedState(UI_STATE.chat.cardAnswered(id))
  const [problem, setProblem] = useState('')
  const [copied, setCopied] = useState(false)
  const locked = answered || !onSay
  const values: Record<string, string> = { to: data.to, text: data.text, ...draft }
  const edit = (change: Record<string, string>) => { setProblem(''); setDraft({ ...values, ...change }) }
  const send = () => {
    if (!values.text.trim() || (!data.post && !values.to.trim())) { setProblem(t(data.post ? 'card.message.noText' : 'card.message.missing')); return }
    setAnswered(true)
    onSay?.(data.post
      ? t('card.message.sayPost', { app: data.app, text: values.text })
      : t('card.message.saySend', { app: data.app, to: values.to, text: values.text }))
  }
  return <div className={styles.email}>
    <Head icon={data.post ? <Megaphone size={16} aria-hidden="true" /> : <MessageCircle size={16} aria-hidden="true" />}
      name={t(data.post ? 'card.message.post' : 'card.message.title', { app: data.app })}
      status={t(answered ? 'card.message.handed' : 'card.email.status.open')} />
    {!data.post && <div className={styles.field}>
      <label htmlFor={`${field}-to`}>{t('approval.email.to')}</label>
      <input id={`${field}-to`} value={values.to} readOnly={locked} autoComplete="off" onChange={event => edit({ to: event.target.value })} />
    </div>}
    <textarea className={styles.message} aria-label={t('card.message.text')} rows={4} value={values.text} readOnly={locked}
      placeholder={t('card.message.text')} onChange={event => edit({ text: event.target.value })} />
    <p className={styles.error} role="alert">{problem}</p>
    <div className={styles.buttons}>
      <Button size="sm" variant="secondary" icon={copied ? <Check size={13} /> : <Copy size={13} />}
        onClick={() => { navigator.clipboard.writeText(values.text).then(() => { setCopied(true); setTimeout(() => setCopied(false), 1500) }).catch(() => {}) }}>
        {t('card.message.copy')}
      </Button>
      <Button size="sm" onClick={send} disabled={locked}>{t(data.post ? 'card.message.publish' : 'approval.email.send')}</Button>
    </div>
  </div>
}

export function Mascot({ data }: { data: MascotCard }) {
  const { t } = useTranslation('chat')
  return <div className={styles.mascot} role="img" aria-label={t(`card.mascot.${data.mood}`)}>
    <CraftBotMascot size={96} state={data.mood === 'thinking' ? 'thinking' : 'resting'}
      reaction={data.mood === 'happy' ? 'happy' : data.mood === 'sorry' ? 'frustrated' : null} />
  </div>
}
