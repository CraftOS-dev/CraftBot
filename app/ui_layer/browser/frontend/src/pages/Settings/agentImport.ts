/**
 * Settings > General > Import from another agent: what the backend sends
 * (app/agent_import/service.py) and what both interfaces, the browser's and
 * the terminal's, say about it.
 */
import { formatList } from '../../i18n/format'

/** A place an agent can come from (app/agent_import/harnesses.py). */
export interface ImportSource {
  /** Its logo too (components/agents). */
  id: string
  name: string
  /** It lives in its maker's cloud, not on a computer. */
  cloud: boolean
  /** Where to write to it. */
  url: string | null
  /** What the user sends to it, so that it writes itself down. */
  request: string
  /** What was found of it on this computer. */
  agents: FoundAgent[]
}

/** The source for an agent that is not in the list. */
export const OTHER = 'other'

export interface FoundAgent {
  app: string
  name: string
  path: string
  /** Unix seconds of the last import. */
  importedAt: number | null
}

export interface ScheduleSlot {
  frequency: 'hourly' | 'daily' | 'weekly' | 'monthly'
  time: string
  /** A weekday name (weekly) or a day of the month (monthly). */
  day: string | null
}

/** "edited": the user changed the imported section here since. */
export type SectionState = 'none' | 'new' | 'same' | 'changed' | 'edited'

interface Item {
  id: string
  name: string
  /** It is here already. */
  known: boolean
}

export interface ImportPlan {
  app: string
  name: string
  /** The agent has a name of its own. */
  named: boolean
  path: string
  persona: SectionState
  about: SectionState
  /** `about` holds rules the user wrote, not what the agent learned. */
  instructions: boolean
  memoryEnabled: boolean
  memory: { new: number; known: number }
  notes: { new: number; known: number }
  skills: Item[]
  schedules: (Item & { slots: ScheduleSlot[]; enabled: boolean })[]
  tools: (Item & { needs: string[] })[]
  stays: {
    schedules: { name: string; reason: 'often' | 'once' | 'event' | 'script' | 'unclear' }[]
    schedulesUnread: boolean
    tools: string[]
    channels: string[]
    bundledSkills: number
    secretLines: number
  }
}

export type FlagPart = 'persona' | 'about' | 'name' | 'memory' | 'notes'
export type ListPart = 'skills' | 'schedules' | 'tools'
export const LIST_PARTS: ListPart[] = ['skills', 'schedules', 'tools']

export type ImportChoice = Record<FlagPart, boolean> & Record<ListPart, string[]>

interface Outcome<T> {
  added: T[]
  /** Names. */
  failed: string[]
}

export interface ImportResult {
  persona?: boolean
  about?: boolean
  name?: string
  memory?: number
  skills?: Outcome<string>
  schedules?: Outcome<string>
  tools?: Outcome<{ name: string; needs: string[] }>
  /** Whole parts that failed. */
  errors: ('persona' | 'about' | 'memory' | ListPart)[]
}

/** The interfaces' own `t`, for keys that are put together here. */
export type Translate = (key: string, options?: Record<string, unknown>) => string

const key = (name: string) => `settings:agentImport.${name}`

/** What is new of a list. */
export const newItems = (plan: ImportPlan, part: ListPart): Item[] => plan[part].filter(item => !item.known)

/** Ticked at first: all that is new, except what costs or changes more than
 *  the user may expect. */
export function firstChoice(plan: ImportPlan): ImportChoice {
  const wanted = (state: SectionState) => state === 'new' || state === 'changed'
  return {
    persona: wanted(plan.persona),
    about: wanted(plan.about),
    name: false,
    memory: plan.memoryEnabled && plan.memory.new > 0,
    notes: false,
    skills: newItems(plan, 'skills').map(item => item.id),
    // One that was switched off in the other app is probably not wanted.
    schedules: plan.schedules.filter(job => !job.known && job.enabled).map(job => job.id),
    tools: newItems(plan, 'tools').map(item => item.id),
  }
}

export const isEmptyChoice = (choice: ImportChoice) =>
  !Object.values(choice).some(value => (Array.isArray(value) ? value.length > 0 : value))

/** "Daily 08:30, 18:00" */
export function slotsText(slots: ScheduleSlot[], t: Translate): string {
  return formatList(slots.map(slot => {
    const day = slot.frequency === 'weekly' ? t(`settings:proactive.weekdays.${slot.day}`) : slot.day
    return t(key(`when.${slot.frequency}`), { time: slot.time, minute: slot.time.slice(3), day })
  }))
}

/** What an earlier import brought. */
export function knownLines(plan: ImportPlan, t: Translate): string[] {
  const lines: string[] = []
  if (plan.persona === 'same') lines.push(t(key('persona')))
  if (plan.about === 'same') lines.push(t(key('about')))
  const notes = plan.memory.known + plan.notes.known
  if (notes) lines.push(t(key('memory'), { count: notes }))
  for (const part of LIST_PARTS) {
    const names = plan[part].filter(item => item.known).map(item => item.name)
    if (names.length) lines.push(`${t(key(part), { count: names.length })}: ${formatList(names)}`)
  }
  return lines
}

/** What the import leaves in the other app, and why. */
export function staysLines(plan: ImportPlan, t: Translate): string[] {
  const { stays } = plan
  const lines = stays.schedules.map(job => t(key(`stays.${job.reason}`), { name: job.name }))
  if (stays.schedulesUnread) lines.push(t(key('stays.schedulesUnread'), { app: plan.app }))
  if (stays.tools.length) lines.push(t(key('stays.tools'), { names: formatList(stays.tools) }))
  if (stays.channels.length) lines.push(t(key('stays.channels'), { names: formatList(stays.channels) }))
  if (stays.bundledSkills) lines.push(t(key('stays.bundled'), { count: stays.bundledSkills, app: plan.app }))
  if (stays.secretLines) lines.push(t(key('stays.secrets'), { count: stays.secretLines }))
  return [...lines, t(key('stays.always'))]
}

const PART_NAMES = {
  persona: key('persona'),
  about: key('about'),
  memory: 'settings:nav.memory',
  skills: 'settings:nav.skills',
  schedules: 'settings:proactive.cronJobs.title',
  tools: 'settings:nav.mcps',
}

/** What an import did, in the words of the plan, and the names of what `failed`. */
export function resultLines(result: ImportResult, t: Translate): { done: string[]; failed: string[] } {
  const done: string[] = []
  if (result.persona) done.push(t(key('persona')))
  if (result.about) done.push(t(key('about')))
  if (result.memory) done.push(t(key('memory'), { count: result.memory }))
  for (const part of LIST_PARTS) {
    const count = result[part]?.added.length
    if (count) done.push(t(key(part), { count }))
  }
  if (result.name) done.push(t(key('name'), { name: result.name }))
  const failed = LIST_PARTS.flatMap(part => result[part]?.failed ?? [])
  return { done, failed: [...failed, ...result.errors.map(part => t(PART_NAMES[part]))] }
}
