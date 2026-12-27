import {
  Archive, Armchair, BarChart3, Bike, BookOpen, Box, Calculator, CalendarDays, ChefHat, Clock, Compass, Contact, CookingPot, FileText,
  Handshake, Inbox, Landmark, Layers, Megaphone, MessageCircle, MessageSquareText, Package, Play, RefreshCw, Search, Settings, Share2,
  ShieldCheck, Soup, Sparkles, Star, Store, Target, Trash2, Truck, Upload, Users, Wallet, Wrench, type LucideIcon,
} from 'lucide-react'
import type { FrameworkRegistryApp } from '../../../types'
import type { CommandKind } from './useAppInfo'

/** The two command line tools an agent has: `a2app` uses an app, `agent-app`
 *  runs and changes it on this computer. */
export type AppTool = 'a2app' | 'agent-app'

/** What a command names an app by, as the framework itself writes it: its
 *  address when it was connected by one, else the first of its name, its id
 *  and its folder that is this app's alone. */
export function commandReference(app: FrameworkRegistryApp, apps: FrameworkRegistryApp[]): string {
  if (app.connection) return app.path
  const alone = (name: string) => !apps.some(other => (other.path !== app.path || other.id !== app.id) && (other.id === name || other.name === name))
  // These characters mean something to a shell, even in quotes.
  if (alone(app.name) && !/["%!$`]/.test(app.name)) return app.name
  return alone(app.id) ? app.id : app.path
}

/** What both tools do in every Agent App, whatever the app declares. The
 *  words for each are in agentapp:commands. */
export const SHARED_COMMANDS = [
  { id: 'look', icon: Compass, tool: 'a2app', commands: [
    { id: 'manual', kind: 'read' }, { id: 'context', kind: 'read' }, { id: 'find', kind: 'read', line: '--find <term>' },
    { id: 'identity', kind: 'read' }, { id: 'whoami', kind: 'read' }, { id: 'events', kind: 'read' }, { id: 'data', kind: 'change' }] },
  { id: 'jobs', icon: MessageSquareText, tool: 'a2app', commands: [
    { id: 'tasks', kind: 'read' }, { id: 'tasksNext', kind: 'change', line: 'tasks next' },
    { id: 'tasksProgress', kind: 'change', line: 'tasks progress <id>' }, { id: 'tasksComplete', kind: 'change', line: 'tasks complete <id>' }] },
  { id: 'run', icon: Play, tool: 'agent-app', commands: [
    { id: 'serve', kind: 'change' }, { id: 'stop', kind: 'change' }, { id: 'open', kind: 'read' }] },
  { id: 'change', icon: Wrench, tool: 'agent-app', commands: [
    { id: 'dev', kind: 'change', locked: true }, { id: 'validate', kind: 'read' }, { id: 'promote', kind: 'change', locked: true },
    { id: 'commit', kind: 'change' }, { id: 'checkpoint', kind: 'change' }] },
  { id: 'keep', icon: Archive, tool: 'agent-app', commands: [
    { id: 'backup', kind: 'change' }, { id: 'restore', kind: 'change' }, { id: 'export', kind: 'read' }] },
  { id: 'framework', icon: RefreshCw, tool: 'agent-app', commands: [
    { id: 'adapterSync', kind: 'change', line: 'adapter-sync' }, { id: 'toolkitSync', kind: 'change', line: 'toolkit-sync' }] },
  { id: 'access', icon: Users, tool: 'agent-app', commands: [
    { id: 'owner', kind: 'change' }, { id: 'invite', kind: 'change' }, { id: 'credential', kind: 'change' }] },
  { id: 'remove', icon: Trash2, tool: 'agent-app', commands: [
    { id: 'forget', kind: 'ask' }, { id: 'remove', kind: 'ask' }] },
] as const satisfies readonly {
  id: string
  icon: LucideIcon
  tool: AppTool
  /** `line` is what is typed when it is more than the id; `locked` ones are
   *  refused while the owner has the app's code locked. */
  commands: readonly { id: string; kind: CommandKind; line?: string; locked?: boolean }[]
}[]

// Apps name their modules in the words of their trade.
const MODULE_ICONS: [LucideIcon, string][] = [
  [BarChart3, 'reports metrics analytics kpis statistics revenue'], [Calculator, 'register payroll runs tax'], [Armchair, 'floor tables'],
  [ChefHat, 'kitchen'], [CalendarDays, 'bookings calendar leave schedule shifts calendars holidays day today events'],
  [Users, 'guests people team employees members roster founders lps investors customers'], [Megaphone, 'marketing campaigns announcements content sns'],
  [Star, 'reviews feedback ratings'], [BookOpen, 'menu handbook learning books'], [Soup, 'items'], [Upload, 'menu-imports imports import'],
  [Package, 'stock assets products holdings portfolio inventory'], [Truck, 'purchasing suppliers'], [CookingPot, 'recipes'],
  [Contact, 'hiring candidates person contacts crm interviews applications'], [Clock, 'hours attendance clock timesheets routines focus'],
  [Wallet, 'money expenses claims transactions accounts balances cashflow budgets payments bills invoices reimbursements bank'],
  [Share2, 'channels network'], [Bike, 'delivery'], [Landmark, 'fiscal funds fund entities'],
  [ShieldCheck, 'safety compliance approvals approval-flows audit policy'], [Store, 'outlets market markets'], [Settings, 'admin settings'], [Box, 'app'],
  [Inbox, 'inbox notifications alerts proposals asks questions'], [FileText, 'notes documents memos briefs letters files templates sops brief'],
  [Target, 'goals objectives key-results cycles krs reviews-cycles'], [Handshake, 'deals pipelines intros offers'], [Sparkles, 'agent ai craftbot'],
  [MessageCircle, 'rooms chat messages comments meetings calls'], [Search, 'search find'],
]
const iconByModule = new Map(MODULE_ICONS.flatMap(([icon, names]) => names.split(' ').map(name => [name, icon] as const)))

export const moduleIcon = (name: string): LucideIcon => iconByModule.get(name) ?? Layers

/** A module's name in words: "menu-imports" reads "Menu imports". */
export const moduleTitle = (name: string): string => {
  const words = name.replace(/[-_]/g, ' ')
  return words.charAt(0).toUpperCase() + words.slice(1)
}
