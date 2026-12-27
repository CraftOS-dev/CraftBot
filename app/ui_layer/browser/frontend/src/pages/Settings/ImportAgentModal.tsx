import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import { Check, ChevronRight, Copy, Loader2 } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Button, Modal, ModalBody, ModalFooter } from '../../components/ui'
import { copyText } from '../../components/MiniBrowser/clipboard'
import { formatDate } from '../../i18n/format'
import {
  LIST_PARTS,
  firstChoice,
  isEmptyChoice,
  knownLines,
  newItems,
  resultLines,
  slotsText,
  staysLines,
  type FlagPart,
  type FoundAgent,
  type ImportChoice,
  type ImportPlan,
  type ImportResult,
  type ListPart,
  type Translate,
} from './agentImport'
import { SettingsInput } from './SettingsLayout'
import { useSettingsWebSocket } from './useSettingsWebSocket'
import styles from './ImportAgentModal.module.css'

type Step = 'search' | 'pick' | 'read' | 'plan' | 'apply' | 'done'
type Reply = {
  success: boolean
  error?: string
  agents?: FoundAgent[]
  plan?: ImportPlan
  result?: ImportResult
}

/** Picked instead of an agent that was found: one the user has a copy of. */
const ANOTHER = ''

/** Settings > General > Import from another agent: pick one, choose what
 *  comes over, see what was done. */
export function ImportAgentModal({ onClose }: { onClose: () => void }) {
  const { t } = useTranslation(['settings', 'common'])
  const say = t as unknown as Translate
  const { send, onMessage } = useSettingsWebSocket()
  const [step, setStep] = useState<Step>('search')
  const [agents, setAgents] = useState<FoundAgent[]>([])
  const [picked, setPicked] = useState(ANOTHER)
  const [folder, setFolder] = useState('')
  const [plan, setPlan] = useState<ImportPlan | null>(null)
  const [choice, setChoice] = useState<ImportChoice | null>(null)
  const [result, setResult] = useState<ImportResult | null>(null)
  const [error, setError] = useState('')
  const askedFolder = useRef(false)

  const read = useCallback((path: string) => {
    setStep('read')
    send('agent_import_plan', { path })
  }, [send])

  useEffect(() => {
    const failed = (reply: Reply, back: Step) => {
      setError(reply.success ? '' : reply.error || t('settings:agentImport.problem'))
      if (!reply.success) setStep(back)
      return !reply.success
    }
    const stops = [
      onMessage('agent_import_find', data => {
        const reply = data as Reply
        if (failed(reply, 'pick')) return
        const found = reply.agents ?? []
        setAgents(known => [...known.filter(agent => !found.some(other => other.path === agent.path)), ...found])
        setPicked(found[0]?.path ?? ANOTHER)
        if (askedFolder.current && found.length === 1) return read(found[0].path)
        setStep('pick')
      }),
      onMessage('agent_import_plan', data => {
        const reply = data as Reply
        if (failed(reply, 'pick') || !reply.plan) return
        setPlan(reply.plan)
        setChoice(firstChoice(reply.plan))
        setStep('plan')
      }),
      onMessage('agent_import_apply', data => {
        const reply = data as Reply
        if (failed(reply, 'plan') || !reply.result) return
        setResult(reply.result)
        setStep('done')
      }),
    ]
    send('agent_import_find')
    return () => stops.forEach(stop => stop())
  }, [onMessage, read, send, t])

  const next = () => {
    setError('')
    if (picked !== ANOTHER) return read(picked)
    askedFolder.current = true
    setStep('search')
    send('agent_import_find', { folder })
  }

  const apply = () => {
    if (!plan || !choice) return
    setError('')
    setStep('apply')
    send('agent_import_apply', { path: plan.path, choice })
  }

  const busy = step === 'search' || step === 'read' || step === 'apply'
  const shown = plan && (step === 'plan' || step === 'apply')
  const title = step === 'done' && plan
    ? t('settings:agentImport.doneTitle', { name: plan.name })
    : shown ? t('settings:agentImport.planTitle', { name: plan.name }) : t('settings:agentImport.title')

  return (
    <Modal isOpen onClose={onClose} title={title} size="md" closeOnOverlayClick={!busy} closeDisabled={step === 'apply'}>
      <ModalBody className={styles.body}>
        {(step === 'search' || step === 'read') && (
          <div className={styles.waiting} role="status">
            <Loader2 size={16} className={styles.spinning} />
            {t(step === 'read' ? 'settings:agentImport.reading' : 'settings:agentImport.searching')}
          </div>
        )}
        {step === 'pick' && (
          <Pick agents={agents} picked={picked} onPick={setPicked} folder={folder} onFolder={setFolder} onNext={next} />
        )}
        {shown && choice && (
          <Plan plan={plan} choice={choice} onChange={setChoice} disabled={step === 'apply'} t={say} />
        )}
        {step === 'done' && result && <Done result={result} t={say} />}
        {error && <p className={styles.error} role="alert">{error}</p>}
      </ModalBody>
      <ModalFooter>
        {step === 'done' ? (
          <Button variant="primary" onClick={onClose}>{t('common:actions.close')}</Button>
        ) : (
          <>
            {shown
              ? <Button variant="secondary" disabled={busy} onClick={() => { setError(''); setStep('pick') }}>{t('common:actions.back')}</Button>
              : <Button variant="secondary" onClick={onClose}>{t('common:actions.cancel')}</Button>}
            {shown ? (
              <Button variant="primary" loading={step === 'apply'} disabled={!choice || isEmptyChoice(choice)} onClick={apply}>
                {t('settings:agentImport.import')}
              </Button>
            ) : (
              <Button variant="primary" disabled={busy || (picked === ANOTHER && !folder.trim())} onClick={next}>
                {t('common:actions.continue')}
              </Button>
            )}
          </>
        )}
      </ModalFooter>
    </Modal>
  )
}

function Pick({ agents, picked, onPick, folder, onFolder, onNext }: {
  agents: FoundAgent[]
  picked: string
  onPick: (path: string) => void
  folder: string
  onFolder: (folder: string) => void
  onNext: () => void
}) {
  const { t } = useTranslation(['settings', 'common'])
  const [copied, setCopied] = useState(false)
  const message = t('settings:agentImport.exportMessage')
  const copy = async () => {
    if (!await copyText(message)) return
    setCopied(true)
    window.setTimeout(() => setCopied(false), 2000)
  }
  return (
    <>
      {agents.length > 0 ? (
        <div role="radiogroup" aria-label={t('settings:agentImport.pick')}>
          {agents.map(agent => (
            <Row
              key={agent.path}
              type="radio"
              checked={picked === agent.path}
              onChange={() => onPick(agent.path)}
              name={agent.name === agent.app ? agent.name : `${agent.name} · ${agent.app}`}
              note={agent.importedAt
                ? `${agent.path} · ${t('settings:agentImport.importedOn', { date: formatDate(agent.importedAt * 1000) })}`
                : agent.path}
            />
          ))}
          <Row type="radio" checked={picked === ANOTHER} onChange={() => onPick(ANOTHER)} name={t('settings:agentImport.another')} />
        </div>
      ) : <p>{t('settings:agentImport.noneFound')}</p>}
      {picked === ANOTHER && (
        <div>
          <p>{t('settings:agentImport.anotherText')}</p>
          <div className={styles.message}>{message}</div>
          <Button variant="secondary" size="sm" icon={copied ? <Check size={14} /> : <Copy size={14} />} onClick={() => void copy()}>
            {t('settings:agentImport.copyMessage')}
          </Button>
          <div className={styles.folder}>
            <SettingsInput
              wide
              aria-label={t('settings:agentImport.folder')}
              placeholder={t('settings:agentImport.folder')}
              value={folder}
              onChange={event => onFolder(event.target.value)}
              onKeyDown={event => { if (event.key === 'Enter' && folder.trim()) onNext() }}
            />
          </div>
        </div>
      )}
    </>
  )
}

function Plan({ plan, choice, onChange, disabled, t }: {
  plan: ImportPlan
  choice: ImportChoice
  onChange: (choice: ImportChoice) => void
  disabled: boolean
  t: Translate
}) {
  const known = knownLines(plan, t)
  const text = (name: string, options?: Record<string, unknown>) => t(`settings:agentImport.${name}`, options)

  const flag = (part: FlagPart, name: string, note: string, extra: { warning?: string; off?: boolean } = {}) => (
    <Row
      key={part}
      checked={choice[part]}
      onChange={checked => onChange({ ...choice, [part]: checked })}
      name={name}
      note={note}
      warning={extra.warning}
      disabled={disabled || extra.off}
    />
  )
  const section = (part: 'persona' | 'about') => {
    const state = plan[part]
    if (state === 'none' || state === 'same') return null
    return flag(part, text(part), text(`${part}To`), { warning: state === 'edited' ? text('edited') : undefined })
  }
  const details = (part: ListPart, id: string) => {
    const job = part === 'schedules' ? plan.schedules.find(item => item.id === id) : undefined
    if (job) return [slotsText(job.slots, t), job.enabled ? '' : text('offThere', { app: plan.app })].filter(Boolean).join(' · ')
    const needs = part === 'tools' ? plan.tools.find(item => item.id === id)?.needs : undefined
    return needs?.length ? text('needs', { keys: needs.join(', ') }) : undefined
  }

  const rows = [
    section('persona'),
    section('about'),
    plan.memory.new > 0 && flag('memory', text('memory', { count: plan.memory.new }), text(plan.memoryEnabled ? 'memoryTo' : 'memoryOff'), { off: !plan.memoryEnabled }),
    plan.notes.new > 0 && flag('notes', text('notes', { count: plan.notes.new }), text(plan.memoryEnabled ? 'notesTo' : 'memoryOff'), { off: !plan.memoryEnabled }),
    ...LIST_PARTS.map(part => {
      const items = newItems(plan, part)
      return items.length > 0 && (
        <ListRow
          key={part}
          name={text(part, { count: items.length })}
          note={text(`${part}To`)}
          items={items.map(item => ({ id: item.id, name: item.name, note: details(part, item.id) }))}
          chosen={choice[part]}
          onChange={ids => onChange({ ...choice, [part]: ids })}
          disabled={disabled}
          showLabel={text('show')}
        />
      )
    }),
  ].filter(Boolean)

  return (
    <>
      <section>
        <h3>{text('comes')}</h3>
        {rows.length ? rows : <p>{text('nothingNew')}</p>}
        {flag('name', text('name', { name: plan.name }), text('nameTo'))}
      </section>
      {known.length > 0 && <Lines title={text('already')} lines={known} />}
      <Lines title={text('staysTitle')} lines={staysLines(plan, t)} />
    </>
  )
}

function Done({ result, t }: { result: ImportResult; t: Translate }) {
  const { done, failed } = resultLines(result, t)
  return (
    <>
      {done.length ? <Lines lines={done} /> : <p>{t('settings:agentImport.nothingDone')}</p>}
      {failed.length > 0 && <Lines title={t('settings:agentImport.failed')} lines={failed} />}
      {!!result.schedules?.added.length && <p>{t('settings:agentImport.switchOn')}</p>}
    </>
  )
}

function Lines({ title, lines }: { title?: string; lines: string[] }) {
  return (
    <section>
      {title && <h3>{title}</h3>}
      <ul className={styles.lines}>{lines.map(line => <li key={line}>{line}</li>)}</ul>
    </section>
  )
}

function Row({ type = 'checkbox', checked, onChange, name, count, note, warning, disabled, partly, children }: {
  type?: 'checkbox' | 'radio'
  checked: boolean
  onChange: (checked: boolean) => void
  name: string
  count?: string
  note?: string
  warning?: string
  disabled?: boolean
  /** Some of the list under it are chosen. */
  partly?: boolean
  children?: ReactNode
}) {
  return (
    <label className={`${styles.item} ${disabled ? styles.itemDisabled : ''}`}>
      <input
        type={type}
        checked={checked}
        disabled={disabled}
        ref={input => { if (input) input.indeterminate = !!partly }}
        onChange={event => onChange(event.target.checked)}
      />
      <span className={styles.itemText}>
        <span className={styles.itemName}>{name}{count && <span className={styles.itemCount}>{count}</span>}</span>
        {note && <span className={styles.itemNote}>{note}</span>}
        {warning && <span className={styles.itemWarning}>{warning}</span>}
      </span>
      {children}
    </label>
  )
}

/** All of a kind in one row; its chevron opens the single ones. */
function ListRow({ name, note, items, chosen, onChange, disabled, showLabel }: {
  name: string
  note: string
  items: { id: string; name: string; note?: string }[]
  chosen: string[]
  onChange: (ids: string[]) => void
  disabled: boolean
  showLabel: string
}) {
  const [open, setOpen] = useState(false)
  const all = chosen.length === items.length
  return (
    <div>
      <Row
        checked={all}
        partly={!all && chosen.length > 0}
        onChange={checked => onChange(checked ? items.map(item => item.id) : [])}
        name={name}
        count={all || !chosen.length ? undefined : `${chosen.length} / ${items.length}`}
        note={note}
        disabled={disabled}
      >
        <button
          type="button"
          className={styles.toggleList}
          aria-expanded={open}
          aria-label={`${showLabel}: ${name}`}
          onClick={event => { event.preventDefault(); setOpen(value => !value) }}
        >
          <ChevronRight size={16} className={`${styles.chevron} ${open ? styles.chevronOpen : ''}`} />
        </button>
      </Row>
      {open && (
        <div className={styles.list}>
          {items.map(item => (
            <Row
              key={item.id}
              checked={chosen.includes(item.id)}
              onChange={checked => onChange(checked ? [...chosen, item.id] : chosen.filter(id => id !== item.id))}
              name={item.name}
              note={item.note}
              disabled={disabled}
            />
          ))}
        </div>
      )}
    </div>
  )
}
