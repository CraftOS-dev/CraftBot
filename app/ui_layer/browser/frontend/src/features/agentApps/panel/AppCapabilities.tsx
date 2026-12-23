import { useLayoutEffect, useMemo, useRef, type ReactNode } from 'react'
import { ChevronRight, Copy, Eye, Lock, PenLine, Search, UserCheck, type LucideIcon } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { IconButton } from '../../../components/ui/IconButton'
import { Button } from '../../../components/ui/Button'
import { useToast } from '../../../contexts/ToastContext'
import { useAppDispatch, useAppSelector } from '../../../store/hooks'
import { setPendingPrefill } from '../../../store/slices/chatInputSlice'
import type { FrameworkRegistryApp } from '../../../types'
import { commandReference, moduleIcon, moduleTitle, SHARED_COMMANDS, type AppTool } from './appCommands'
import type { AppCommandGroup, CommandKind } from './useAppInfo'
import navStyles from '../../../components/layout/NavBar.module.css'
import styles from './AppPanel.module.css'

type KindFilter = 'all' | 'read' | 'change' | 'approve'

/** What the person looks at in the list; the panel keeps it between tabs. */
export interface CapabilitiesView { query: string; kind: KindFilter; area: string; command: string; all: boolean }
export const CAPABILITIES_START: CapabilitiesView = { query: '', kind: 'all', area: '', command: '', all: false }

interface Command {
  key: string
  tool: AppTool
  name: string
  description: string
  kind: CommandKind
  params: { name: string; required: boolean; description: string }[]
  /** What is typed after the app's name. */
  line: string
  /** Refused while the owner has the app's code locked. */
  blocked: boolean
  /** One of the app's own commands, which the person can ask for. */
  own: boolean
}
interface Area { key: string; title: string; summary: string; icon: LucideIcon; commands: Command[] }

const KIND_ICONS: Record<CommandKind, LucideIcon> = { read: Eye, change: PenLine, propose: UserCheck, ask: UserCheck }
const FILTERS: { id: KindFilter; icon?: LucideIcon }[] = [{ id: 'all' }, { id: 'read', icon: Eye }, { id: 'change', icon: PenLine }, { id: 'approve', icon: UserCheck }]
/** Areas of the app shown before "Show more". */
const FEW = 6
/** Results of a search shown at once. */
const FOUND = 40

const passes = (kind: CommandKind, filter: KindFilter) =>
  filter === 'all' || kind === filter || (filter === 'approve' && (kind === 'propose' || kind === 'ask'))

/**
 * Every command CraftBot can run on this app, by area: the app's own, then
 * what works in every Agent App. While a search is typed `children` (the rest
 * of the Info tab) gives way to its results.
 */
export function AppCapabilities({ app, groups, codeLocked, view, onView, children }: {
  app: FrameworkRegistryApp
  /** The app's own commands; undefined until they are read. */
  groups?: AppCommandGroup[]
  codeLocked: boolean
  view: CapabilitiesView
  onView: (view: CapabilitiesView) => void
  children: ReactNode
}) {
  const { t } = useTranslation(['agentapp', 'common', 'nav'])
  const reference = useAppSelector(state => commandReference(app, state.agentApp.framework.apps))
  const remote = !!app.connection
  const { query, kind, all } = view
  const term = query.trim().toLowerCase()

  const own = useMemo<Area[]>(() => (groups ?? []).map(group => ({
    key: group.name,
    title: moduleTitle(group.name || app.name),
    summary: group.summary.charAt(0).toUpperCase() + group.summary.slice(1),
    icon: moduleIcon(group.name),
    commands: group.commands.map(command => ({
      ...command,
      key: `${group.name}/${command.name}`,
      tool: 'a2app' as const,
      line: [group.name, command.name, ...command.params.filter(param => param.required).map(param => `--${param.name} <${param.name}>`)].filter(Boolean).join(' '),
      blocked: false,
      own: true,
    })),
  })), [groups, app.name])
  const shared = useMemo<Area[]>(() => SHARED_COMMANDS.filter(group => !remote || group.tool === 'a2app').map(group => {
    const commands = group.commands.map((command): Command => {
      const line: string = 'line' in command ? command.line : command.id
      return {
        key: `*${group.id}/${command.id}`, tool: group.tool, name: line.replace(/ ?<[^>]*>/g, ''), line, kind: command.kind, params: [], own: false,
        description: t(`agentapp:commands.${command.id}`), blocked: codeLocked && 'locked' in command,
      }
    })
    return { key: `*${group.id}`, title: t(`agentapp:commands.groups.${group.id}`), summary: commands[0].description, icon: group.icon, commands }
  }), [remote, codeLocked, t])

  const every = [...own, ...shared].flatMap(area => area.commands)
  const filtered = (areas: Area[]) => areas
    .map(area => ({ ...area, commands: area.commands.filter(command => passes(command.kind, kind)) }))
    .filter(area => area.commands.length > 0)
  const ownShown = filtered(own), sharedShown = filtered(shared)
  const few = all ? ownShown : ownShown.slice(0, FEW)
  const hidden = ownShown.length - few.length + sharedShown.length
  const found = term ? every.filter(command => passes(command.kind, kind)
    && `${command.name} ${command.description} ${command.line}`.toLowerCase().includes(term)) : []

  // A new search or filter starts at its first result, with the search field
  // where it is.
  const top = useRef<HTMLDivElement>(null)
  const looking = `${term}|${kind}`
  const looked = useRef(looking)
  useLayoutEffect(() => {
    if (looked.current === looking) return
    looked.current = looking
    const body = top.current?.closest<HTMLElement>('[role=tabpanel]')
    if (!body || !top.current) return
    const start = top.current.getBoundingClientRect().top - body.getBoundingClientRect().top + body.scrollTop
    body.scrollTop = Math.min(body.scrollTop, start)
  }, [looking])

  const row = (command: Command) => <CommandRow key={command.key} command={command} reference={reference} open={view.command === command.key}
    onToggle={() => onView({ ...view, command: view.command === command.key ? '' : command.key })} />
  const area = (item: Area) => {
    const open = view.area === item.key
    return <div key={item.key}>
      <button type="button" className={styles.area} aria-expanded={open} onClick={() => onView({ ...view, area: open ? '' : item.key, command: '' })}>
        <span className={styles.areaIcon}><item.icon size={16} /></span>
        <span className={styles.areaText}>
          <span className={styles.areaName}>{item.title}</span>
          {item.summary && <span className={styles.areaSummary}>{item.summary}</span>}
        </span>
        <span className={styles.count}>{item.commands.length}</span>
        <ChevronRight size={14} className={`${styles.chevron} ${open ? styles.chevronOpen : ''}`} />
      </button>
      {open && <div className={styles.areaCommands}>{item.commands.map(row)}</div>}
    </div>
  }

  return <>
    <section className={styles.capabilities}>
      <h3 className={styles.sectionTitle}>{t('agentapp:capabilities.title')}</h3>
      <div ref={top} />
      <div className={styles.capabilitiesTop}>
        <label className={styles.find}>
          <Search size={14} aria-hidden="true" />
          <input value={query} placeholder={t('agentapp:capabilities.find')} aria-label={t('agentapp:capabilities.find')}
            onChange={event => onView({ ...view, query: event.target.value, command: '' })} />
        </label>
        <div className={styles.kinds} role="group" aria-label={t('agentapp:capabilities.show')}>
          {FILTERS.map(({ id, icon: Icon }) => (
            <button key={id} type="button" aria-pressed={kind === id} className={`${styles.kind} ${kind === id ? styles.kindOn : ''}`}
              onClick={() => onView({ ...view, kind: id, command: '' })}>
              {Icon && <Icon size={13} />}
              {t(`agentapp:capabilities.filter.${id}`)}
              {groups && <span className={styles.kindCount}>{every.filter(command => passes(command.kind, id)).length}</span>}
            </button>
          ))}
        </div>
      </div>
      {term ? <>
        <h4 className={styles.subheading}>{found.length ? t('agentapp:capabilities.found', { count: found.length }) : t('agentapp:capabilities.noneFound')}</h4>
        <div>{found.slice(0, FOUND).map(row)}</div>
        {found.length > FOUND && <p className={styles.note}>{t('agentapp:capabilities.firstFound', { count: FOUND })}</p>}
      </> : <>
        {!groups && <div role="status" aria-label={t('agentapp:capabilities.reading')}>
          {[0, 1, 2].map(row => <div key={row} className={styles.areaPending}>
            <span className={styles.areaIcon} />
            <span className={styles.areaText}><span className={styles.pending} /><span className={`${styles.pending} ${styles.pendingWide}`} /></span>
          </div>)}
        </div>}
        {few.map(area)}
        {all && sharedShown.length > 0 && <h4 className={`${styles.subheading} ${styles.sharedHeading}`}>{t('agentapp:capabilities.shared')}</h4>}
        {all && sharedShown.map(area)}
        {(all || hidden > 0) && <div className={styles.showMore}>
          <button type="button" className={navStyles.showMoreRow} onClick={() => onView({ ...view, all: !all, area: '', command: '' })}>
            {all ? t('common:actions.showLess') : t('nav:sidebar.showMoreCount', { count: hidden })}
          </button>
        </div>}
      </>}
    </section>
    {!term && children}
  </>
}

function CommandRow({ command, reference, open, onToggle }: { command: Command; reference: string; open: boolean; onToggle: () => void }) {
  const { t } = useTranslation('agentapp')
  const dispatch = useAppDispatch()
  const { showToast } = useToast()
  const Icon = command.blocked ? Lock : KIND_ICONS[command.kind]
  const note = t(`capabilities.note.${command.blocked ? 'blocked' : command.kind === 'change' && command.tool === 'agent-app' ? 'run' : command.kind}`)
  // Each argument stays in one piece when the line wraps.
  const words = [command.tool, `"${reference}"`, ...(command.line.match(/--\S+ <[^>]*>|\S+/g) ?? [])]
  const copy = () => void navigator.clipboard.writeText(words.join(' ')).then(() => showToast('success', t('capabilities.copied')))
  const ask = () => {
    // The first clause of what it does starts the request; the person ends it.
    const what = (command.description || moduleTitle(command.name.split('.').join(' '))).split(/[:.;(]/)[0].trim()
    dispatch(setPendingPrefill(command.kind === 'read'
      ? t('capabilities.askRead', { what: what.charAt(0).toLowerCase() + what.slice(1) })
      : t('capabilities.askChange', { what })))
  }
  return <div className={`${styles.command} ${open ? styles.commandOpen : ''}`}>
    <button type="button" className={styles.commandButton} aria-expanded={open} onClick={onToggle}>
      <span className={styles.commandKind} title={note}><Icon size={14} /></span>
      <span className={styles.commandText}>
        <span className={styles.commandName}>{command.name}</span>
        <span className={styles.commandDescription}>{command.description || t('capabilities.noDescription')}</span>
      </span>
    </button>
    {open && <div className={styles.commandMore}>
      {command.params.length > 0 && <div className={styles.params}>
        {command.params.map(param => (
          <span key={param.name} className={`${styles.param} ${param.required ? styles.paramRequired : ''}`}
            title={[t(param.required ? 'capabilities.required' : 'capabilities.optional'), param.description].filter(Boolean).join('. ')}>{param.name}</span>
        ))}
      </div>}
      <div className={styles.cli}>
        <code>{words.map((word, index) => <span key={index}>{word}</span>)}</code>
        <IconButton size="sm" icon={<Copy size={16} />} tooltip={t('capabilities.copy')} aria-label={t('capabilities.copy')} onClick={copy} />
      </div>
      <div className={styles.commandFoot}>
        <span>{note}</span>
        {command.own && <Button variant="secondary" size="sm" onClick={ask}>{t('capabilities.ask')}</Button>}
      </div>
    </div>}
  </div>
}
