import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import { AlertTriangle, Check, ChevronDown, Clock, Contact, Copy, ExternalLink, FileDown, Loader2, NotebookText, Package, Plug, Tag, UserRound, Waypoints } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router-dom'
import { AgentLogo } from '../../components/agents/AgentLogo'
import { copyText } from '../../components/MiniBrowser/clipboard'
import { Button, IconButton, Modal, ModalBody, ModalFooter } from '../../components/ui'
import { formatDate } from '../../i18n/format'
import { useAppSelector } from '../../store/hooks'
import { selectAgentProfilePictureUrl } from '../../store/selectors/agent'
import { choose, readDrop, upload, type Dropped } from './agentFolder'
import {
  LIST_PARTS,
  OTHER,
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
  type ImportSource,
  type ListPart,
  type Translate,
} from './agentImport'
import { useSettingsWebSocket } from './useSettingsWebSocket'
import styles from './ImportAgentModal.module.css'

type Step = 'search' | 'sources' | 'get' | 'which' | 'read' | 'plan' | 'apply' | 'done'
type Reply = {
  success: boolean
  error?: string
  sources?: ImportSource[]
  agents?: FoundAgent[]
  plan?: ImportPlan
  result?: ImportResult
}

const PART_ICONS = {
  persona: UserRound, about: Contact, memory: Waypoints, notes: NotebookText,
  skills: Package, schedules: Clock, tools: Plug, name: Tag,
}
/** How often CraftBot looks for the file the other agent saves. */
const LOOK_MS = 3000
/** How long the copy button shows that it copied. */
const COPIED_MS = 2000

/** Settings > General > Import from another agent: say where the agent lives
 *  now, let CraftBot get it from there, choose what comes over. */
export function ImportAgentModal({ onClose }: { onClose: () => void }) {
  const { t } = useTranslation(['settings', 'common'])
  const say = t as unknown as Translate
  const { send, onMessage } = useSettingsWebSocket()
  const [step, setStep] = useState<Step>('search')
  const [sources, setSources] = useState<ImportSource[]>([])
  const [source, setSource] = useState<ImportSource | null>(null)
  const [agents, setAgents] = useState<FoundAgent[]>([])
  const [plan, setPlan] = useState<ImportPlan | null>(null)
  const [choice, setChoice] = useState<ImportChoice | null>(null)
  const [result, setResult] = useState<ImportResult | null>(null)
  const [error, setError] = useState('')
  const now = useRef({ step, source })
  now.current = { step, source }

  const read = useCallback((agent: FoundAgent) => {
    setError('')
    setStep('read')
    send('agent_import_plan', { path: agent.path })
  }, [send])

  /** One agent: show what it brings. Several: ask which. */
  const open = useCallback((found: FoundAgent[]) => {
    setAgents(found)
    if (found.length === 1) read(found[0])
    else { setError(''); setStep('which') }
  }, [read])

  useEffect(() => {
    const failed = (reply: Reply, back: Step) => {
      if (reply.success) return false
      setError(reply.error || t('settings:agentImport.problem'))
      setStep(back)
      return true
    }
    const stops = [
      onMessage('agent_import_find', data => {
        const reply = data as Reply
        if (failed(reply, 'sources') || !reply.sources) return
        setSources(reply.sources)
        setStep(was => was === 'search' ? 'sources' : was)
      }),
      onMessage('agent_import_look', data => {
        const reply = data as Reply
        if (now.current.step === 'get' && reply.agents?.length) open(reply.agents)
      }),
      onMessage('agent_import_plan', data => {
        const reply = data as Reply
        if (failed(reply, 'sources') || !reply.plan) return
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
    return () => {
      stops.forEach(stop => stop())
      send('agent_import_discard')
    }
  }, [onMessage, open, send, t])

  const pick = (picked: ImportSource) => {
    setSource(picked)
    setError('')
    if (picked.agents.length) open(picked.agents)
    else setStep('get')
  }

  const take = useCallback(async (dropped: Dropped | null) => {
    const { source: from } = now.current
    if (!dropped || !from) return
    setError('')
    setStep('read')
    const reply = await upload(from.id, dropped).catch(() => null)
    if (reply?.success && reply.agents?.length) return open(reply.agents)
    setError(reply?.error || t('settings:agentImport.problem'))
    setStep('get')
  }, [open, t])

  const back = () => {
    setError('')
    if (step === 'plan' && agents.length > 1) setStep('which')
    else { setSource(null); setStep('sources'); send('agent_import_find') }
  }
  const apply = () => {
    if (!plan || !choice) return
    setError('')
    setStep('apply')
    send('agent_import_apply', { path: plan.path, choice })
  }

  const busy = step === 'search' || step === 'read' || step === 'apply'
  const name = source?.id === OTHER ? t('settings:agentImport.yourAgent') : source?.name ?? ''
  const title = step === 'search' || step === 'sources' || !source ? t('settings:agentImport.from')
    : step === 'done' && plan ? t('settings:agentImport.doneTitle', { name: plan.name })
    : step === 'which' ? t('settings:agentImport.which')
    : t('settings:agentImport.planTitle', { name: (step === 'plan' || step === 'apply') && plan?.named ? `${source.name || ''} · ${plan.name}`.replace(/^ · /, '') : name })
  const hasFooter = step !== 'search' && step !== 'sources' && step !== 'read'

  return (
    <Modal isOpen onClose={onClose} title={title} size="md" closeOnOverlayClick={!busy} closeDisabled={step === 'apply'}>
      <ModalBody className={`${styles.body} ${hasFooter ? '' : styles.full}`}>
        {source && step !== 'sources' && step !== 'search' && (
          <Journey source={source} state={step === 'done' ? 'done' : step === 'read' || step === 'apply' ? 'moving' : 'still'} />
        )}
        {step === 'search' && <div className={styles.waiting} role="status"><Loader2 size={20} className={styles.spinning} /></div>}
        {step === 'sources' && <Sources sources={sources} onPick={pick} />}
        {step === 'get' && source && <Get source={source} name={name} onTake={take} look={() => send('agent_import_look', { source: source.id })} />}
        {step === 'which' && <Which agents={agents} source={source} onPick={read} />}
        {step === 'read' && <p className={styles.status} role="status">{t('settings:agentImport.reading')}</p>}
        {(step === 'plan' || step === 'apply') && plan && choice && (
          <Plan plan={plan} choice={choice} onChange={setChoice} disabled={step === 'apply'} t={say} />
        )}
        {step === 'done' && result && <Done result={result} t={say} />}
        {error && <p className={styles.error} role="alert">{error}</p>}
      </ModalBody>
      {hasFooter && step !== 'done' && (
        <ModalFooter>
          <Button variant="secondary" disabled={busy} onClick={back}>{t('common:actions.back')}</Button>
          {(step === 'plan' || step === 'apply') && (
            <Button variant="primary" loading={step === 'apply'} disabled={!choice || isEmptyChoice(choice)} onClick={apply}>
              {t('settings:agentImport.import')}
            </Button>
          )}
        </ModalFooter>
      )}
      {step === 'done' && result && <DoneFooter result={result} onClose={onClose} />}
    </Modal>
  )
}

/** From the old agent to this one. */
function Journey({ source, state }: { source: ImportSource; state: 'still' | 'moving' | 'done' }) {
  const picture = useAppSelector(selectAgentProfilePictureUrl)
  return (
    <div className={styles.journey} data-state={state} aria-hidden="true">
      <span className={styles.place}><AgentLogo id={source.id} size={34} /></span>
      <span className={styles.way}>{state === 'done' ? <Check size={18} /> : [0, 1, 2, 3, 4].map(dot => <i key={dot} />)}</span>
      <span className={styles.place}><img src={picture} alt="" /></span>
    </div>
  )
}

function Sources({ sources, onPick }: { sources: ImportSource[]; onPick: (source: ImportSource) => void }) {
  const { t } = useTranslation('settings')
  const here = sources.filter(source => source.agents.length), others = sources.filter(source => !source.agents.length)
  const grid = (list: ImportSource[]) => (
    <div className={styles.sources}>
      {list.map(source => (
        <button key={source.id} type="button" className={styles.source} onClick={() => onPick(source)}>
          <AgentLogo id={source.id} size={32} />
          <span>{source.id === OTHER ? t('agentImport.other') : source.name}</span>
        </button>
      ))}
    </div>
  )
  if (!here.length) return grid(others)
  return (
    <>
      <section><h3>{t('agentImport.here')}</h3>{grid(here)}</section>
      <section><h3>{t('agentImport.elsewhere')}</h3>{grid(others)}</section>
    </>
  )
}

/** The agent is not on this computer, or has no files of its own: it writes
 *  itself down, and CraftBot takes the file. */
function Get({ source, name, onTake, look }: {
  source: ImportSource
  name: string
  onTake: (dropped: Dropped | null) => void
  look: () => void
}) {
  const { t } = useTranslation('settings')
  // The step stays done; its button can copy again.
  const [sent, setSent] = useState(false)
  const [copied, setCopied] = useState(false)
  const [over, setOver] = useState(false)
  const latest = useRef({ onTake, look })
  latest.current = { onTake, look }

  useEffect(() => {
    latest.current.look()
    const timer = window.setInterval(() => latest.current.look(), LOOK_MS)
    // Anywhere in the window counts: a file beside the area must not open.
    const onDragOver = (event: DragEvent) => { event.preventDefault(); setOver(true) }
    const onDragLeave = (event: DragEvent) => { if (!event.relatedTarget) setOver(false) }
    const onDrop = (event: DragEvent) => {
      event.preventDefault()
      setOver(false)
      if (event.dataTransfer) void readDrop(event.dataTransfer).then(dropped => latest.current.onTake(dropped))
    }
    const onPaste = (event: ClipboardEvent) => {
      const [file] = event.clipboardData?.files ?? [], text = event.clipboardData?.getData('text') ?? ''
      if (file || text.includes('{')) latest.current.onTake({ file: file ?? new File([text], 'answer.txt') })
    }
    window.addEventListener('dragover', onDragOver)
    window.addEventListener('dragleave', onDragLeave)
    window.addEventListener('drop', onDrop)
    window.addEventListener('paste', onPaste)
    return () => {
      window.clearInterval(timer)
      window.removeEventListener('dragover', onDragOver)
      window.removeEventListener('dragleave', onDragLeave)
      window.removeEventListener('drop', onDrop)
      window.removeEventListener('paste', onPaste)
    }
  }, [])

  useEffect(() => {
    if (!copied) return
    const timer = window.setTimeout(() => setCopied(false), COPIED_MS)
    return () => window.clearTimeout(timer)
  }, [copied])

  const copy = async () => {
    if (!await copyText(source.request)) return
    setSent(true)
    setCopied(true)
  }
  const copyLabel = t(copied ? 'agentImport.copied' : 'agentImport.copyButton')

  return (
    <ol className={styles.steps}>
      <li data-done={sent}>
        <div className={styles.request}>
          <div className={styles.requestHead}>
            <span>{t('agentImport.copy')}</span>
            <IconButton size="sm" icon={copied ? <Check size={16} /> : <Copy size={16} />} tooltip={copyLabel} aria-label={copyLabel} onClick={() => void copy()} />
          </div>
          <pre className={styles.prompt} tabIndex={0}>{source.request}</pre>
        </div>
      </li>
      <li>
        <span>{t('agentImport.send', { name })}</span>
        {source.url && (
          <Button variant="secondary" size="sm" icon={<ExternalLink size={13} />} onClick={() => window.open(source.url!, '_blank', 'noopener')}>
            {t('agentImport.openButton')}
          </Button>
        )}
      </li>
      <li>
        <button type="button" className={styles.drop} data-over={over} onClick={() => void choose(!source.cloud && source.id !== OTHER).then(onTake)}>
          <FileDown size={26} strokeWidth={1.5} />
          <span className={styles.dropTitle}>{t(source.cloud ? 'agentImport.dropFile' : 'agentImport.dropAny')}</span>
          <span className={styles.dropNote}>{t(source.cloud ? 'agentImport.chooseOrPaste' : 'agentImport.choose')}</span>
        </button>
      </li>
    </ol>
  )
}

function Which({ agents, source, onPick }: { agents: FoundAgent[]; source: ImportSource | null; onPick: (agent: FoundAgent) => void }) {
  const { t } = useTranslation('settings')
  return (
    <div className={styles.agents}>
      {agents.map(agent => (
        <button key={agent.path} type="button" className={styles.agent} onClick={() => onPick(agent)}>
          <AgentLogo id={source?.id ?? ''} size={22} />
          <span>{agent.name}</span>
          {agent.importedAt && <small>{t('agentImport.importedOn', { date: formatDate(agent.importedAt * 1000) })}</small>}
        </button>
      ))}
    </div>
  )
}

function Plan({ plan, choice, onChange, disabled, t }: {
  plan: ImportPlan
  choice: ImportChoice
  onChange: (choice: ImportChoice) => void
  disabled: boolean
  t: Translate
}) {
  const text = (name: string, options?: Record<string, unknown>) => t(`settings:agentImport.${name}`, options)
  const flag = (part: FlagPart, name: string, extra: { warning?: string; note?: string; off?: boolean } = {}) => (
    <Row key={part} part={part} checked={choice[part]} onChange={checked => onChange({ ...choice, [part]: checked })}
      name={name} note={extra.note} warning={extra.warning} disabled={disabled || extra.off} />
  )
  const section = (part: 'persona' | 'about') => {
    const state = plan[part]
    if (state === 'none' || state === 'same') return null
    return flag(part, text(part === 'about' && plan.instructions ? 'instructions' : part), { warning: state === 'edited' ? text('edited') : undefined })
  }
  const notes = (part: 'memory' | 'notes') => plan[part].new > 0 && flag(part, text(part, { count: plan[part].new }), {
    note: plan.memoryEnabled ? undefined : text('memoryOff'),
    off: !plan.memoryEnabled,
  })
  const details = (part: ListPart, id: string) => {
    const job = part === 'schedules' ? plan.schedules.find(item => item.id === id) : undefined
    if (job) return slotsText(job.slots, t)
    return part === 'tools' && plan.tools.find(item => item.id === id)?.needs.length ? text('needsKey') : undefined
  }
  const rows = [
    section('persona'),
    section('about'),
    notes('memory'),
    ...LIST_PARTS.map(part => {
      const items = newItems(plan, part)
      return items.length > 0 && (
        <ListRow key={part} part={part} name={text(part, { count: items.length })}
          items={items.map(item => ({ id: item.id, name: item.name, note: details(part, item.id) }))}
          chosen={choice[part]} onChange={ids => onChange({ ...choice, [part]: ids })} disabled={disabled} showLabel={text('show')} />
      )
    }),
    notes('notes'),
  ].filter(Boolean)
  const known = knownLines(plan, t)

  return (
    <>
      <div className={styles.rows}>
        {rows.length ? <>{rows}{plan.named && flag('name', text('name', { name: plan.name }))}</> : <p className={styles.status}>{text('nothingNew')}</p>}
      </div>
      <div>
        {known.length > 0 && <Fold title={text('already')} lines={known} />}
        <Fold title={text('staysTitle')} lines={staysLines(plan, t)} />
      </div>
    </>
  )
}

function Done({ result, t }: { result: ImportResult; t: Translate }) {
  const { done, failed } = resultLines(result, t)
  return (
    <>
      <ul className={styles.results}>
        {done.map(line => <li key={line}><Check size={15} />{line}</li>)}
        {failed.map(line => <li key={line} data-failed><AlertTriangle size={15} />{t('settings:agentImport.failedOne', { name: line })}</li>)}
      </ul>
      {!done.length && !failed.length && <p className={styles.status}>{t('settings:agentImport.nothingDone')}</p>}
      {!!result.schedules?.added.length && <p className={styles.status}>{t('settings:agentImport.switchOn')}</p>}
    </>
  )
}

function DoneFooter({ result, onClose }: { result: ImportResult; onClose: () => void }) {
  const { t } = useTranslation(['settings', 'common'])
  const navigate = useNavigate()
  return (
    <ModalFooter>
      {!!result.schedules?.added.length && (
        <Button variant="secondary" onClick={() => { onClose(); navigate('/settings?tab=proactive') }}>{t('settings:agentImport.showSchedules')}</Button>
      )}
      <Button variant="primary" onClick={onClose}>{t('common:actions.done')}</Button>
    </ModalFooter>
  )
}

/** A quiet line that opens what few people need. */
function Fold({ title, lines }: { title: string; lines: string[] }) {
  const [open, setOpen] = useState(false)
  return (
    <div className={styles.fold}>
      <button type="button" aria-expanded={open} onClick={() => setOpen(value => !value)}>
        {title}<ChevronDown size={14} className={open ? styles.turned : undefined} />
      </button>
      {open && <ul>{lines.map(line => <li key={line}>{line}</li>)}</ul>}
    </div>
  )
}

function Row({ part, checked, onChange, name, note, warning, disabled, partly, children }: {
  part?: keyof typeof PART_ICONS
  checked: boolean
  onChange: (checked: boolean) => void
  name: string
  note?: string
  warning?: string
  disabled?: boolean
  /** Some of the list under it are chosen. */
  partly?: boolean
  children?: ReactNode
}) {
  const Icon = part && PART_ICONS[part]
  return (
    <label className={styles.row} data-disabled={disabled || undefined}>
      <input type="checkbox" checked={checked} disabled={disabled} ref={input => { if (input) input.indeterminate = !!partly }}
        onChange={event => onChange(event.target.checked)} />
      {Icon && <Icon size={17} strokeWidth={1.75} />}
      <span className={styles.rowName}>{name}</span>
      {warning ? <small data-warning>{warning}</small> : note && <small>{note}</small>}
      {children}
    </label>
  )
}

/** All of a kind in one row; its chevron opens the single ones. */
function ListRow({ part, name, items, chosen, onChange, disabled, showLabel }: {
  part: ListPart
  name: string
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
      <Row part={part} checked={all} partly={!all && chosen.length > 0} name={name} disabled={disabled}
        note={all || !chosen.length ? undefined : `${chosen.length} / ${items.length}`}
        onChange={checked => onChange(checked ? items.map(item => item.id) : [])}>
        <button type="button" className={styles.more} aria-expanded={open} aria-label={`${showLabel}: ${name}`}
          onClick={event => { event.preventDefault(); setOpen(value => !value) }}>
          <ChevronDown size={16} className={open ? styles.turned : undefined} />
        </button>
      </Row>
      {open && (
        <div className={styles.inner}>
          {items.map(item => (
            <Row key={item.id} checked={chosen.includes(item.id)} name={item.name} note={item.note} disabled={disabled}
              onChange={checked => onChange(checked ? [...chosen, item.id] : chosen.filter(id => id !== item.id))} />
          ))}
        </div>
      )}
    </div>
  )
}
