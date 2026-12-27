/**
 * Settings > General > Import from another agent, as rows of the tab's form:
 * pick an agent (or name the folder with a copy of one), choose what comes
 * over, see what was done. Logic and strings are the browser's own.
 */
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { send } from '../../state/hooks'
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
} from '../../../../browser/frontend/src/pages/Settings/agentImport'
import { formatDate } from '../../../../browser/frontend/src/i18n/format'
import { copyToClipboard } from './connectClipboard'
import type { FormController, FormRow } from './coreForm'
import { useInbound } from './coreHooks'

type State =
  | { step: 'closed' }
  | { step: 'search' }
  | { step: 'read' }
  | { step: 'pick'; another: boolean }
  | { step: 'plan' | 'apply'; plan: ImportPlan; choice: ImportChoice }
  | { step: 'done'; plan: ImportPlan; result: ImportResult }

type Reply = { success: boolean; error?: string; agents?: FoundAgent[]; plan?: ImportPlan; result?: ImportResult }
type Say = (text: string, tone?: 'success' | 'error', ms?: number | null) => void

export function useAgentImport(form: FormController, say: Say): FormRow[] {
  const { t: translate } = useTranslation(['settings', 'common'])
  const t = translate as unknown as Translate
  const text = (name: string, options?: Record<string, unknown>) => t(`settings:agentImport.${name}`, options)
  const [state, setState] = useState<State>({ step: 'closed' })
  const [agents, setAgents] = useState<FoundAgent[]>([])

  const failed = (reply: Reply, back: State) => {
    if (reply.success) return false
    say(reply.error || t('common:status.saveFailed'), 'error', 10000)
    setState(back)
    return true
  }
  useInbound('agent_import_find', data => {
    const reply = data as Reply
    if (state.step !== 'search' || failed(reply, { step: 'pick', another: true })) return
    const found = reply.agents ?? []
    setAgents(known => [...known.filter(agent => !found.some(other => other.path === agent.path)), ...found])
    setState({ step: 'pick', another: found.length === 0 })
    form.select(found.length ? `agentImport.${found[0].path}` : 'agentImport.copy')
  })
  useInbound('agent_import_plan', data => {
    const reply = data as Reply
    if (state.step !== 'read' || failed(reply, { step: 'pick', another: false }) || !reply.plan) return
    setState({ step: 'plan', plan: reply.plan, choice: firstChoice(reply.plan) })
    form.select('agentImport.persona')
  })
  useInbound('agent_import_apply', data => {
    const reply = data as Reply
    if (state.step !== 'apply' || failed(reply, { ...state, step: 'plan' }) || !reply.result) return
    setState({ step: 'done', plan: state.plan, result: reply.result })
    form.select('agentImport.close')
  })

  const find = (folder?: string) => {
    setState({ step: 'search' })
    send('agent_import_find', folder ? { folder } : {})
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

  if (state.step === 'pick') {
    const rows: FormRow[] = [heading]
    for (const agent of agents) {
      rows.push({
        kind: 'action',
        id: `agentImport.${agent.path}`,
        label: agent.name === agent.app ? agent.name : `${agent.name} · ${agent.app}`,
        detail: agent.importedAt ? text('importedOn', { date: formatDate(agent.importedAt * 1000) }) : agent.path,
        onRun: () => {
          setState({ step: 'read' })
          send('agent_import_plan', { path: agent.path })
        },
      })
    }
    if (!agents.length) rows.push(note(text('noneFound')))
    if (!state.another) {
      rows.push({ kind: 'action', id: 'agentImport.another', label: text('another'), onRun: () => setState({ step: 'pick', another: true }) })
    } else {
      rows.push(
        note(text('anotherText')),
        ...text('exportMessage').split('\n').filter(Boolean).map(line => note(line)),
        {
          kind: 'action',
          id: 'agentImport.copy',
          label: text('copyMessage'),
          onRun: () => {
            void copyToClipboard(text('exportMessage')).then(copied => {
              if (copied.ok) say(t('common:actions.copied'), 'success')
            })
          },
        },
        { kind: 'text', id: 'agentImport.folder', label: text('folder'), value: '', onSubmit: folder => folder.trim() && find(folder) },
      )
    }
    return [...rows, close(t('common:actions.cancel'))]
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
    rows.push(flag(part, text(part), text(edited ? 'edited' : `${part}To`), false, edited))
  }
  for (const part of ['memory', 'notes'] as const) {
    if (plan[part].new) rows.push(flag(part, text(part, { count: plan[part].new }), text(plan.memoryEnabled ? `${part}To` : 'memoryOff'), !plan.memoryEnabled))
  }
  const detail = (part: ListPart, id: string) => {
    const job = part === 'schedules' ? plan.schedules.find(item => item.id === id) : undefined
    if (job) return [slotsText(job.slots, t), job.enabled ? '' : text('offThere', { app: plan.app })].filter(Boolean).join(' · ')
    const needs = part === 'tools' ? plan.tools.find(item => item.id === id)?.needs : undefined
    return needs?.length ? text('needs', { keys: needs.join(', ') }) : undefined
  }
  for (const part of LIST_PARTS) {
    const items = newItems(plan, part)
    if (!items.length) continue
    rows.push({ kind: 'note', text: `${text(part, { count: items.length })}. ${text(`${part}To`)}` })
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
  rows.push(flag('name', text('name', { name: plan.name }), text('nameTo')))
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
