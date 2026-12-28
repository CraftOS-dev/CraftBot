/**
 * Settings > General > Import from another agent, as rows of the tab's form:
 * say where the agent lives now, get it from there (or from the file it
 * writes), choose what comes over, see what was done. Logic and strings are
 * the browser's own.
 */
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { send } from '../../state/hooks'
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
} from '../../../../browser/frontend/src/pages/Settings/agentImport'
import { formatDate } from '../../../../browser/frontend/src/i18n/format'
import { copyToClipboard } from './connectClipboard'
import type { FormController, FormRow } from './coreForm'
import { useInbound } from './coreHooks'

type State =
  | { step: 'closed' }
  | { step: 'search' }
  | { step: 'read' }
  | { step: 'sources' }
  | { step: 'get'; source: ImportSource }
  | { step: 'which'; agents: FoundAgent[] }
  | { step: 'plan' | 'apply'; plan: ImportPlan; choice: ImportChoice }
  | { step: 'done'; plan: ImportPlan; result: ImportResult }

type Reply = { success: boolean; error?: string; sources?: ImportSource[]; agents?: FoundAgent[]; plan?: ImportPlan; result?: ImportResult }
/** How often CraftBot looks for the file the other agent saves. */
const LOOK_MS = 3000
type Say = (text: string, tone?: 'success' | 'error', ms?: number | null) => void

export function useAgentImport(form: FormController, say: Say): FormRow[] {
  const { t: translate } = useTranslation(['settings', 'common'])
  const t = translate as unknown as Translate
  const text = (name: string, options?: Record<string, unknown>) => t(`settings:agentImport.${name}`, options)
  const [state, setState] = useState<State>({ step: 'closed' })
  const [sources, setSources] = useState<ImportSource[]>([])

  const failed = (reply: Reply, back: State) => {
    if (reply.success) return false
    say(reply.error || text('problem'), 'error', 10000)
    setState(back)
    return true
  }
  /** One agent: show what it brings. Several: ask which. */
  const open = (found: FoundAgent[]) => {
    if (found.length > 1) {
      setState({ step: 'which', agents: found })
      form.select(`agentImport.${found[0].path}`)
      return
    }
    setState({ step: 'read' })
    send('agent_import_plan', { path: found[0].path })
  }
  useInbound('agent_import_find', data => {
    const reply = data as Reply
    if (state.step !== 'search' || failed(reply, { step: 'closed' }) || !reply.sources) return
    // Those on this computer first.
    const found = [...reply.sources].sort((a, b) => Number(b.agents.length > 0) - Number(a.agents.length > 0))
    setSources(found)
    setState({ step: 'sources' })
    form.select(`agentImport.${found[0].id}`)
  })
  const arrived = (data: unknown) => {
    const reply = data as Reply
    if (state.step !== 'get') return
    if (!reply.success) say(reply.error || text('problem'), 'error', 10000)
    else if (reply.agents?.length) open(reply.agents)
  }
  useInbound('agent_import_look', arrived)
  useInbound('agent_import_open', arrived)
  const waitingFor = state.step === 'get' ? state.source.id : null
  useEffect(() => {
    if (!waitingFor) return
    const look = () => send('agent_import_look', { source: waitingFor })
    look()
    const timer = setInterval(look, LOOK_MS)
    return () => clearInterval(timer)
  }, [waitingFor])
  useInbound('agent_import_plan', data => {
    const reply = data as Reply
    if (state.step !== 'read' || failed(reply, { step: 'sources' }) || !reply.plan) return
    setState({ step: 'plan', plan: reply.plan, choice: firstChoice(reply.plan) })
    form.select('agentImport.persona')
  })
  useInbound('agent_import_apply', data => {
    const reply = data as Reply
    if (state.step !== 'apply' || failed(reply, { ...state, step: 'plan' }) || !reply.result) return
    setState({ step: 'done', plan: state.plan, result: reply.result })
    form.select('agentImport.close')
  })

  const find = () => {
    setState({ step: 'search' })
    send('agent_import_find')
  }
  const note = (line: string, tone?: 'error' | 'warn'): FormRow => ({ kind: 'note', text: line, tone, indent: 4 })
  const close = (label: string): FormRow => ({ kind: 'action', id: 'agentImport.close', label, onRun: () => setState({ step: 'closed' }) })

  const heading: FormRow = { kind: 'heading', text: text('title') }
  if (state.step === 'closed') {
    return [heading, { kind: 'note', text: text('tip') }, { kind: 'action', id: 'agentImport', label: text('import'), onRun: () => find() }]
  }
  if (state.step === 'search' || state.step === 'read') {
    return [heading, note(text(state.step === 'read' ? 'reading' : 'searching'))]
  }

  if (state.step === 'sources') {
    return [
      { kind: 'heading', text: text('from') },
      ...sources.map((source): FormRow => ({
        kind: 'action',
        id: `agentImport.${source.id}`,
        label: source.id === OTHER ? text('other') : source.name,
        detail: source.agents.length ? text('here') : undefined,
        onRun: () => {
          if (source.agents.length) return open(source.agents)
          setState({ step: 'get', source })
          form.select('agentImport.copy')
        },
      })),
      close(t('common:actions.cancel')),
    ]
  }

  if (state.step === 'which') {
    return [
      { kind: 'heading', text: text('which') },
      ...state.agents.map((agent): FormRow => ({
        kind: 'action',
        id: `agentImport.${agent.path}`,
        label: agent.name,
        detail: agent.importedAt ? text('importedOn', { date: formatDate(agent.importedAt * 1000) }) : undefined,
        onRun: () => open([agent]),
      })),
      close(t('common:actions.cancel')),
    ]
  }

  if (state.step === 'get') {
    const { source } = state
    const name = source.id === OTHER ? text('yourAgent') : source.name
    return [
      { kind: 'heading', text: text('planTitle', { name }) },
      {
        kind: 'action',
        id: 'agentImport.copy',
        label: `1. ${text('copy')}`,
        onRun: () => {
          void copyToClipboard(source.request).then(copied => {
            if (copied.ok) say(t('common:actions.copied'), 'success')
          })
        },
      },
      note(`2. ${text('send', { name })}${source.url ? `: ${source.url}` : ''}`),
      { kind: 'text', id: 'agentImport.folder', label: `3. ${text('folder')}`, value: '', onSubmit: path => path.trim() && send('agent_import_open', { source: source.id, path }) },
      close(t('common:actions.cancel')),
    ]
  }

  if (state.step === 'done') {
    const { done, failed: problems } = resultLines(state.result, t)
    return [
      { kind: 'heading', text: text('doneTitle', { name: state.plan.name }) },
      ...(done.length ? done.map(line => note(line)) : [note(text('nothingDone'))]),
      ...(problems.length ? [note(`${text('failed')}:`, 'error'), ...problems.map(line => note(line, 'error'))] : []),
      ...(state.result.schedules?.added.length ? [note(text('switchOn'))] : []),
      close(t('common:actions.close')),
    ]
  }

  const { plan, choice } = state
  const busy = state.step === 'apply'
  const change = (part: Partial<ImportChoice>) => setState({ step: 'plan', plan, choice: { ...choice, ...part } })
  const flag = (part: FlagPart, label: string, detail: string, off = false, warn = false): FormRow => ({
    kind: 'toggle',
    id: `agentImport.${part}`,
    label,
    value: choice[part],
    detail,
    detailTone: warn ? 'warn' : 'muted',
    disabled: busy || off,
    onChange: value => change({ [part]: value }),
  })
  const rows: FormRow[] = [{ kind: 'heading', text: `${text('planTitle', { name: plan.name })} · ${text('comes')}` }]
  for (const part of ['persona', 'about'] as const) {
    if (plan[part] === 'none' || plan[part] === 'same') continue
    const edited = plan[part] === 'edited'
    rows.push(flag(part, text(part === 'about' && plan.instructions ? 'instructions' : part), edited ? text('edited') : '', false, edited))
  }
  for (const part of ['memory', 'notes'] as const) {
    if (plan[part].new) rows.push(flag(part, text(part, { count: plan[part].new }), plan.memoryEnabled ? '' : text('memoryOff'), !plan.memoryEnabled))
  }
  const detail = (part: ListPart, id: string) => {
    const job = part === 'schedules' ? plan.schedules.find(item => item.id === id) : undefined
    if (job) return slotsText(job.slots, t)
    return part === 'tools' && plan.tools.find(item => item.id === id)?.needs.length ? text('needsKey') : undefined
  }
  for (const part of LIST_PARTS) {
    const items = newItems(plan, part)
    if (!items.length) continue
    rows.push({ kind: 'note', text: text(part, { count: items.length }) })
    for (const item of items) {
      rows.push({
        kind: 'toggle',
        id: `agentImport.${part}.${item.id}`,
        label: item.name,
        value: choice[part].includes(item.id),
        detail: detail(part, item.id),
        disabled: busy,
        onChange: on => change({ [part]: on ? [...choice[part], item.id] : choice[part].filter(id => id !== item.id) }),
      })
    }
  }
  if (plan.named) rows.push(flag('name', text('name', { name: plan.name }), ''))
  const known = knownLines(plan, t)
  if (known.length) rows.push({ kind: 'note', text: `${text('already')}:` }, ...known.map(line => note(line)))
  rows.push({ kind: 'note', text: `${text('staysTitle')}:` }, ...staysLines(plan, t).map(line => note(line)))
  rows.push({
    kind: 'action',
    id: 'agentImport.apply',
    label: text('import'),
    tone: 'brand',
    disabled: busy || isEmptyChoice(choice),
    onRun: () => {
      setState({ step: 'apply', plan, choice })
      send('agent_import_apply', { path: plan.path, choice })
    },
  })
  return [...rows, close(t('common:actions.cancel'))]
}
