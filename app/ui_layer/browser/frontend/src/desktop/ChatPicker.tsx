import { useEffect, useId, useRef, useState, type KeyboardEvent, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Box, Check, ChevronDown, MessageCircle, MessageSquare, Plus } from 'lucide-react'
import { useAppSelector } from '../store/hooks'
import { selectChatSessions, sessionApp } from '../store/selectors/sessions'
import styles from './Desktop.module.css'

const TALL = 320
/** Room above the button that is enough to open there, clear of the message box. */
const ENOUGH = 200
/** To the button and to the screen's edge together. */
const MARGIN = 24

/** Which chat the message goes to: main, a new one, or any other. Its list
 *  has the sidebar's icons and stays on the screen. */
export function ChatPicker({ value, within, onPick }: {
  value: string
  /** The screen's edges, in the page. */
  within: { top: number; bottom: number }
  onPick: (sessionId: string) => void
}) {
  const { t } = useTranslation('desktop')
  const chats = useAppSelector(selectChatSessions)
  const menuId = useId()
  const root = useRef<HTMLDivElement>(null)
  const button = useRef<HTMLButtonElement>(null)
  const menu = useRef<HTMLDivElement>(null)
  const [open, setOpen] = useState<{ up: boolean; maxHeight: number } | null>(null)
  const rows = () => [...(menu.current?.querySelectorAll<HTMLButtonElement>('button') ?? [])]

  const show = () => {
    const at = button.current!.getBoundingClientRect()
    const over = at.top - within.top - MARGIN, under = within.bottom - at.bottom - MARGIN
    const up = over >= ENOUGH || over >= under
    setOpen({ up, maxHeight: Math.min(TALL, up ? over : under) })
  }
  useEffect(() => {
    if (!open) return
    ;(rows().find(row => row.getAttribute('aria-checked') === 'true') ?? rows()[0])?.focus()
    const outside = (event: PointerEvent) => { if (!root.current?.contains(event.target as Node)) setOpen(null) }
    document.addEventListener('pointerdown', outside)
    return () => document.removeEventListener('pointerdown', outside)
  }, [open])
  const onKeyDown = (event: KeyboardEvent) => {
    const all = rows(), now = all.indexOf(document.activeElement as HTMLButtonElement)
    const to = { ArrowDown: now + 1, ArrowUp: now - 1, Home: 0, End: all.length - 1 }[event.key]
    if (to !== undefined) { event.preventDefault(); all[(to + all.length) % all.length]?.focus() }
    else if (event.key === 'Escape') { event.preventDefault(); setOpen(null); button.current?.focus() }
    else if (event.key === 'Tab') setOpen(null)
  }

  const row = (id: string, name: string, icon: ReactNode) => <button key={id} type="button" role="menuitemradio" aria-checked={id === value} title={name}
    className={styles.pick} onClick={() => { setOpen(null); onPick(id) }}>
    {icon}<span>{name}</span>{id === value && <Check size={14} aria-hidden="true" />}
  </button>
  const chat = chats.find(chat => chat.id === value)
  const name = value === 'main' ? t('ask.main') : chat?.title || t('ask.newChat')
  return <div ref={root} className={styles.to}>{t('ask.to')}
    <button ref={button} type="button" className={styles.picked} title={name} aria-label={`${t('ask.to')} ${name}`}
      aria-haspopup="menu" aria-expanded={!!open} aria-controls={open ? menuId : undefined}
      onClick={() => (open ? setOpen(null) : show())}
      onKeyDown={event => { if (event.key === 'ArrowDown' && !open) { event.preventDefault(); show() } }}>
      <span>{name}</span><ChevronDown size={12} aria-hidden="true" />
    </button>
    {open && <div ref={menu} id={menuId} role="menu" aria-label={t('ask.to')} onKeyDown={onKeyDown}
      className={`${styles.picks} ${open.up ? styles.picksUp : ''}`} style={{ maxHeight: open.maxHeight }}>
      {row('main', t('ask.main'), <MessageSquare size={14} aria-hidden="true" />)}
      {row('new', t('ask.newChat'), <Plus size={14} aria-hidden="true" />)}
      {chats.length > 0 && <div className={styles.pickList}>
        {chats.map(chat => row(chat.id, chat.title || t('ask.newChat'), sessionApp(chat) ? <Box size={14} aria-hidden="true" /> : <MessageCircle size={14} aria-hidden="true" />))}
      </div>}
    </div>}
  </div>
}
