import { useCallback, useEffect, useMemo, useRef, useState, type CSSProperties, type DragEvent as ReactDragEvent, type PointerEvent as ReactPointerEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { Box, EyeOff, MessageCircle, MessagesSquare, Moon, SlidersHorizontal } from 'lucide-react'
import { CraftBotMascot, DRAFT_MASCOT_EXIT_MS, prefersReducedMotion, useMascot, useMascotAgent } from '@mascot'
import { changeDesktopMascot, useDesktopMascot, type DesktopMascotState } from '../features/desktopMascot/state'
import { usePersistedState } from '../hooks'
import { setUiLanguage } from '../i18n/config'
import { resolveSupportedLanguage } from '../i18n/languages'
import { getSocketClient } from '../store/socket/socketInstance'
import { useAppDispatch, useAppSelector } from '../store/hooks'
import { selectAgentName } from '../store/selectors/agent'
import { selectConnected } from '../store/selectors/connection'
import { selectSessionStatus } from '../store/slices/streamSlice'
import { selectGeneralSettingsValues } from '../store/selectors/generalSettings'
import { setPendingPrefill } from '../store/slices/chatInputSlice'
import { RESOURCES, useResource } from '../store/resources'
import { UI_STATE } from '../store/uiState'
import { host, onHost, type Shape, type Stand } from './bridge'
import { AppsBubble, AskBubble, BubbleGuard, ByeBubble, ChatBubble, ChatsBubble, NoticeBubble, QuietBubble, SettingsBubble } from './bubbles'
import { FEET_AT, PILL, fan, placeBubble, roomOf, statusTop } from './geometry'
import { RoundMenu, type MenuItem } from './RoundMenu'
import { StatusPill } from './StatusPill'
import { useSwing } from './swing'
import { useNotices } from './useNotices'
import styles from './Desktop.module.css'

const SIZES = { small: 72, medium: 96, large: 128 }
/** How far it walks to either side of where it was put. */
const WALK = 150
const BUBBLE_WIDTH = 340
const HOVER_MS = 260
const LEAVE_MS = 200
/** Around the open menu the cursor may stray this far. */
const STRAY = 24
/** And around the mascot, before it stops looking at it. */
const OFF_IT = 10
/** The cursor moved this near: it is alive for a while. Else it rests. */
const NEAR = 160
const NEAR_FOR_MS = 4000
const SHAPES_EVERY_MS = 100
const BYE_MS = 3500
/** Its antenna calls for this long, every so often, while something waits. */
const CALL_MS = 4000
const CALL_EVERY_MS = 12_000

type Panel =
  | { kind: 'ask'; sessionId: string; files: File[] }
  | { kind: 'chat'; sessionId: string }
  | { kind: 'chats' | 'apps' | 'quiet' | 'settings' | 'bye' }

const NO_FILES: File[] = []

interface Place { feet: { x: number; y: number }; size: { width: number; height: number }; stand: Stand; /** When the page came. */ away: boolean }

/** The page of the mascot's window (desktop/mascot). */
export function DesktopPage() {
  const settings = useDesktopMascot()
  const [place, setPlace] = useState<Place | null>(null)
  const pixels = settings ? SIZES[settings.size] : null
  const { hideInFullScreen, private: isPrivate, shortcut } = settings ?? { hideInFullScreen: true, private: false, shortcut: '' }

  // CraftBot's language, as everywhere.
  useResource(RESOURCES.generalSettings)
  useResource(RESOURCES.securityApprovals)
  const language = useAppSelector(selectGeneralSettingsValues)?.language
  useEffect(() => { if (language) setUiLanguage(resolveSupportedLanguage(language) ?? 'en') }, [language])

  // Tell the program how the mascot is, and CraftBot whether it got the shortcut.
  useEffect(() => {
    if (!pixels) return
    let off = false
    void (async () => {
      const { feet: [x, y], size: [width, height], away = false } = await host.ready()
      const { stand, shortcut: free } = await host.options({ size: pixels, hideInFullScreen, private: isPrivate, shortcut })
      if (off) return
      if (stand) setPlace({ feet: { x, y }, size: { width, height }, stand, away })
      getSocketClient().send('desktop_shortcut', { free })
    })()
    return () => { off = true }
  }, [pixels, hideInFullScreen, isPrivate, shortcut])

  const setStand = useCallback((stand: Stand) => setPlace(now => now && { ...now, stand }), [])
  if (!settings || !place) return null
  return <Mascot settings={settings} place={place} onStand={setStand} />
}

function Mascot({ settings, place, onStand }: { settings: DesktopMascotState; place: Place; onStand: (stand: Stand) => void }) {
  const { t } = useTranslation('desktop')
  const dispatch = useAppDispatch()
  const { feet, stand } = place
  const size = SIZES[settings.size]
  const room = useMemo(() => roomOf(stand, feet, place.size), [stand, feet, place.size])

  const [panel, setPanel] = useState<Panel | null>(null)
  const [menu, setMenu] = useState(false)
  const [held, setHeld] = useState(false)
  const [away, setAway] = useState(place.away)
  const [snipping, setSnipping] = useState(false)
  const [overBubble, setOverBubble] = useState(false)
  const [near, setNear] = useState(false)
  const [hovered, setHovered] = useState(false)
  const [quietUntil, setQuietUntil] = usePersistedState(UI_STATE.desktop.quietUntil)
  const quiet = useIsBefore(quietUntil)

  const bubble = useRef<HTMLDivElement>(null)
  const menuBox = useRef<HTMLDivElement>(null)

  // ── What it does ──────────────────────────────────────────────────
  const name = useAppSelector(selectAgentName)
  const connected = useAppSelector(selectConnected)
  const running = useAppSelector(state => state.agent.runStateBySession)
  const busy = Object.keys(running)
  const works = connected && busy.length > 0
  const status = useAppSelector(state => (busy.length === 1 ? selectSessionStatus(state, busy[0]) : undefined))
  const leaving = !settings.on

  const { shown, waiting, unread, close, sayNext } = useNotices({
    speaks: settings.speaks, quiet: quiet || away, held: quiet || away || held || !!panel || leaving,
    covered: !!panel || menu || held || snipping || leaving, hovered: overBubble,
  })
  const needy = useMemo(() => new Set([...waiting, ...(shown ? [shown] : [])]
    .filter(notice => notice.kind === 'need' && notice.sessionId).map(notice => notice.sessionId!)), [waiting, shown])
  const calls = useCalls(waiting.length > 0 || shown?.kind === 'need')

  // ── The keyboard: only for its own text boxes ─────────────────────
  const speaking = !!panel || !!shown
  // Asked for again, the message box takes it again: the user may have gone to
  // another window since.
  useEffect(() => { if (panel?.kind === 'ask') host.keyboard(true) }, [panel])
  useEffect(() => { if (!speaking) host.keyboard(false) }, [speaking])
  const wantsKeyboard = (event: ReactPointerEvent) => {
    if ((event.target as Element).closest('textarea, input:not([type=checkbox]), [contenteditable]')) host.keyboard(true)
  }

  // ── Its body: one, whatever it does, so nothing it does ends in a jump ──
  const quietly = quiet || away
  const speaks = !menu && !held && !snipping && !leaving && (!!panel || !!shown)
  const attends = (hovered || menu) && !held && !leaving
  const [calm] = useState(prefersReducedMotion)
  const jumps = works && !attends && !speaks && !held && !leaving && !calm
  const strolls = settings.walks && !works && !attends && !held && !leaving && !panel && !shown && !waiting.length
  const walk = { left: Math.min(0, Math.max(-WALK, room.left + size / 2)), right: Math.max(0, Math.min(WALK, room.right - size / 2)) }
  const { wanderRef: walker, handleClick, position: offset, goHome, mascotProps } = useMascot({
    maxAmplitude: (walk.right - walk.left) / 2, driftMiddle: (walk.left + walk.right) / 2,
    still: calm || !(jumps || strolls || leaving), roams: true, jumps, leaving, attends, lifted: held,
  })
  const lands = useRef<HTMLDivElement>(null)
  const swings = useRef<HTMLDivElement>(null)
  const swing = useSwing(swings, calm)

  const closePanel = useCallback(() => setPanel(null), [])
  const closeMenu = useCallback(() => setMenu(false), [])
  const ask = useCallback((sessionId = 'main', files = NO_FILES) => {
    setMenu(false)
    setPanel({ kind: 'ask', sessionId, files })
  }, [])
  /** The shortcut: the message box, as it is when it is open. */
  const askNow = useCallback(() => {
    setMenu(false)
    setPanel(now => (now?.kind === 'ask' ? { ...now } : { kind: 'ask', sessionId: 'main', files: NO_FILES }))
  }, [])
  const hide = () => setPanel({ kind: 'bye' })
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      // The message box's own menus close first.
      if (event.key !== 'Escape' || event.defaultPrevented) return
      if (panel) closePanel()
      else if (shown) close(shown)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [panel, shown, close, closePanel])
  useEffect(() => {
    if (panel?.kind !== 'bye') return
    const timer = window.setTimeout(() => changeDesktopMascot({ on: false }), BYE_MS)
    return () => window.clearTimeout(timer)
  }, [panel?.kind])
  useEffect(() => {
    if (!leaving) return
    setPanel(null)
    setMenu(false)
    const timer = window.setTimeout(host.leave, DRAFT_MASCOT_EXIT_MS)
    return () => window.clearTimeout(timer)
  }, [leaving])

  // A setting that was not saved, "Hide" too: the settings say so.
  useEffect(() => { if (settings.saveFailed) setPanel({ kind: 'settings' }) }, [settings.saveFailed])

  // ── The cursor, from the program ──────────────────────────────────
  const canHover = !panel && !held && !leaving
  const canHoverRef = useRef(canHover)
  canHoverRef.current = canHover
  const menuRef = useRef(menu)
  menuRef.current = menu
  const cursorAt = useRef({ x: 0, y: 0 })
  useEffect(() => {
    let open = 0, shut = 0, far = 0
    const over = (box: Element | null, x: number, y: number, margin = 0) => {
      const r = box?.getBoundingClientRect()
      return !!r && x >= r.left - margin && x <= r.right + margin && y >= r.top - margin && y <= r.bottom + margin
    }
    const clear = () => { window.clearTimeout(open); window.clearTimeout(shut); open = shut = 0 }
    const off = onHost(message => {
      if (message.stand) onStand(message.stand)
      if (message.moved) swing.moved(message.moved)
      if (message.landed !== undefined) {
        if (message.landed) onStand(message.landed)
        setHeld(false)
        swing.letGo()
        if (!calm) lands.current?.animate(LANDING, { duration: 320, easing: 'ease-in' })
      }
      if (message.away !== undefined) setAway(message.away)
      if (message.ask) askNow()
      if (message.cursor === undefined) return
      const { x, y } = cursorAt.current = message.cursor ?? { x: -1, y: -1 }
      // The eyes follow the cursor also where the page gets no events.
      if (message.cursor && !message.cursor.inside) lookAt(x, y)
      setOverBubble(over(bubble.current, x, y))
      const body = walker.current
      const onBot = over(body, x, y)
      setHovered(was => over(body, x, y, was ? OFF_IT : 0))
      if (over(body, x, y, NEAR)) {
        setNear(true)
        window.clearTimeout(far)
        far = window.setTimeout(() => setNear(false), NEAR_FOR_MS)
      }
      if (menuRef.current) {
        // Its choices count where they will be, also while they come out.
        const parts = [...(menuBox.current?.children ?? [])].map(child => {
          const { offsetLeft: left, offsetTop: top, offsetWidth, offsetHeight } = child as HTMLElement
          return { left, top, right: left + offsetWidth, bottom: top + offsetHeight }
        })
        const near = [body!.getBoundingClientRect(), ...parts].reduce((box, r) => (
          { left: Math.min(box.left, r.left), top: Math.min(box.top, r.top), right: Math.max(box.right, r.right), bottom: Math.max(box.bottom, r.bottom) }))
        const inside = x >= near.left - STRAY && x <= near.right + STRAY && y >= near.top - STRAY && y <= near.bottom + STRAY
        if (inside) { window.clearTimeout(shut); shut = 0 } else shut ||= window.setTimeout(() => { shut = 0; setMenu(false) }, LEAVE_MS)
      } else if (onBot && canHoverRef.current) {
        open ||= window.setTimeout(() => { open = 0; if (canHoverRef.current) setMenu(true) }, HOVER_MS)
      } else if (open) clear()
    })
    return () => { off(); clear(); window.clearTimeout(far) }
  }, [askNow, onStand, walker, swing, calm])
  // Hovered, it looks at the cursor at once, also when that lies still now.
  useEffect(() => { if (attends) lookAt(cursorAt.current.x, cursorAt.current.y) }, [attends])
  // And it is awake, for as long as after any other sign of the user.
  const { resetIdleTimer } = useMascotAgent()
  useEffect(() => { if (hovered) resetIdleTimer() }, [hovered, resetIdleTimer])

  // ── Dragging and dropping ─────────────────────────────────────────
  const press = useRef<{ x: number; y: number; dragged: boolean } | null>(null)
  const onPointerDown = (event: ReactPointerEvent) => { if (event.button === 0) press.current = { x: event.clientX, y: event.clientY, dragged: false } }
  const onPointerMove = (event: ReactPointerEvent) => {
    const from = press.current
    if (!from || from.dragged || Math.hypot(event.clientX - from.x, event.clientY - from.y) < 5) return
    from.dragged = true
    event.currentTarget.setPointerCapture(event.pointerId)
    setMenu(false)
    // It comes under the hand, and on its walk back to its point in the
    // window; the window eases to there by the same curve.
    const body = walker.current!.getBoundingClientRect()
    host.grab(swing.take({ x: from.x - body.left - body.width / 2, y: from.y - feet.y }, size))
    setHeld(true)
    goHome()
  }
  const onPointerUp = () => {
    const from = press.current
    press.current = null
    if (from?.dragged) {
      void host.release().then(dragged => { if (!dragged) { setHeld(false); swing.letGo() } })
    } else if (from) {
      handleClick()
      setMenu(false)
      if (panel) closePanel()
      else if (shown) close(shown)
      else if (!sayNext()) ask()
    }
  }
  const onDrop = (event: ReactDragEvent) => {
    event.preventDefault()
    const files = Array.from(event.dataTransfer.files)
    const text = event.dataTransfer.getData('text/uri-list') || event.dataTransfer.getData('text/plain')
    if (!files.length && !text) return
    if (!files.length) dispatch(setPendingPrefill(text))
    ask('main', files)
  }

  // ── Where things go ───────────────────────────────────────────────
  // Put somewhere else, or on other screens: that is where it stands.
  useEffect(goHome, [stand, goHome])
  const items: MenuItem[] = [
    { key: 'ask', icon: MessageCircle, act: () => ask() },
    { key: 'chats', icon: MessagesSquare, act: () => setPanel({ kind: 'chats' }) },
    { key: 'apps', icon: Box, act: () => setPanel({ kind: 'apps' }) },
    { key: 'hide', icon: EyeOff, act: hide },
    { key: 'settings', icon: SlidersHorizontal, act: () => setPanel({ kind: 'settings' }) },
    { key: 'quiet', icon: Moon, act: () => setPanel({ kind: 'quiet' }) },
  ].map(item => ({ ...item, label: t(`menu.${item.key}` as 'menu.ask') }))
  const at = placeBubble(Math.min(BUBBLE_WIDTH, room.right - room.left - 24), offset, size, room)
  const bubbleStyle: CSSProperties & { '--tail': string } = {
    left: feet.x + at.left, width: Math.min(BUBBLE_WIDTH, room.right - room.left - 24), maxHeight: at.maxHeight, '--tail': `${at.tail}px`,
    ...(at.above ? { bottom: place.size.height - feet.y + at.gap } : { top: feet.y + at.gap }),
  }

  const top = statusTop(size, room, menu ? fan(items.length, offset, size, room) : [])
  const chip = works && !leaving && !held && !quietly && !snipping && (menu || !speaks)
  // How much is new, in the place of the status while nothing else is shown.
  // One that says all news by itself needs no number.
  const count = settings.speaks !== 'news' && !chip && !speaks && !menu && !held && !snipping && !leaving ? unread : 0

  useShapes()

  return <div className={styles.page} onPointerDownCapture={wantsKeyboard} onContextMenu={event => event.preventDefault()}>
    <div className={`${styles.bot} ${held ? styles.held : ''}`}
      style={{ left: feet.x, top: feet.y - size * FEET_AT, width: size * 0.82, height: size, visibility: snipping ? 'hidden' : undefined }}
      role="button" aria-label={t('hint', { name })}
      onPointerDown={onPointerDown} onPointerMove={onPointerMove} onPointerUp={onPointerUp} onPointerCancel={onPointerUp}
      onContextMenu={() => { if (!leaving && !held) { setPanel(null); setMenu(true) } }}
      onDragOver={event => event.preventDefault()} onDrop={onDrop}>
      <div ref={lands} className={styles.body}>
        <div ref={swings} className={styles.swings}>
          <div ref={walker} className={styles.walker} title={name} data-walker="" data-mascot={jumps ? 'jumping' : mascotProps.state}>
            <CraftBotMascot size={size} {...mascotProps} beacon={calls || mascotProps.beacon} rests={!near} />
            {count > 0 && top !== null && <div className={styles.count} aria-label={t('waiting', { number: count })}
              style={{ top: size * FEET_AT + top + (PILL.height - 20) / 2 }}>{count}</div>}
          </div>
        </div>
      </div>
    </div>
    {chip && top !== null && <StatusPill text={busy.length > 1 ? t('severalWork', { number: busy.length }) : status || t('works')}
      x={offset} top={top} room={room} feet={feet} calm={calm} />}
    <RoundMenu open={menu} items={items} x={offset} size={size} room={room} feet={feet} boxRef={menuBox} onClose={closeMenu} />
    {(panel || shown) && !leaving && <div ref={bubble} role="dialog" aria-label={name} data-solid={speaks ? '' : undefined}
      className={`${styles.bubble} ${at.above ? '' : styles.under} ${panel?.kind === 'ask' ? styles.open : ''}`} style={{ ...bubbleStyle, visibility: speaks ? 'visible' : 'hidden' }}>
      <BubbleGuard what={panel ? `${panel.kind} ${'sessionId' in panel ? panel.sessionId : ''}` : shown?.id ?? ''} onClose={() => { if (panel) closePanel(); else if (shown) close(shown) }}>
        {!panel ? shown && <NoticeBubble key={shown.id} notice={shown} onClose={() => close(shown)} onReply={id => { close(shown); ask(id) }} />
          : panel.kind === 'ask' ? <AskBubble sessionId={panel.sessionId} asked={panel} within={{ top: feet.y + room.top, bottom: feet.y + room.bottom }} files={panel.files} onClose={closePanel} onSent={closePanel} onSnip={setSnipping}
              onSession={id => setPanel({ kind: 'ask', sessionId: id, files: NO_FILES })} />
          : panel.kind === 'chats' ? <ChatsBubble needy={needy} onClose={closePanel} onNew={() => ask('new')} onChat={id => setPanel({ kind: 'chat', sessionId: id })} />
          : panel.kind === 'chat' ? <ChatBubble sessionId={panel.sessionId} onReply={() => ask(panel.sessionId)} onClose={closePanel} />
          : panel.kind === 'apps' ? <AppsBubble onClose={closePanel} />
          : panel.kind === 'quiet' ? <QuietBubble quiet={quiet} onQuiet={setQuietUntil} onClose={closePanel} />
          : panel.kind === 'settings' ? <SettingsBubble settings={settings} onHide={hide} onClose={closePanel} />
          : <ByeBubble onClose={closePanel} />}
      </BubbleGuard>
    </div>}
  </div>
}

const LANDING: Keyframe[] = [
  { transform: 'translateY(-10px) scale(0.95, 1.06)' },
  { transform: 'translateY(3px) scale(1.18, 0.82)' },
  { transform: 'none' },
]

const lookAt = (x: number, y: number) => window.dispatchEvent(new MouseEvent('mousemove', { clientX: x, clientY: y }))

/** Whether it is earlier than `time` (epoch ms), kept true to the clock. */
function useIsBefore(time: number): boolean {
  const [, tick] = useState(0)
  const left = time - Date.now()
  useEffect(() => {
    if (left <= 0) return
    const timer = window.setTimeout(() => tick(n => n + 1), Math.min(left + 50, 60_000))
    return () => window.clearTimeout(timer)
  })
  return left > 0
}

/** True for a while every so often: the antenna calls, and rests. */
function useCalls(on: boolean): boolean {
  const [calls, setCalls] = useState(false)
  useEffect(() => {
    if (!on) return
    let end = 0
    const call = () => { setCalls(true); end = window.setTimeout(() => setCalls(false), CALL_MS) }
    call()
    const timer = window.setInterval(call, CALL_EVERY_MS)
    return () => { window.clearInterval(timer); window.clearTimeout(end); setCalls(false) }
  }, [on])
  return calls
}

/** What is drawn, for the program: only there does the window take clicks.
 *  The message box's own menus count too, wherever they open. */
function useShapes() {
  useEffect(() => {
    let last = ''
    const look = () => {
      const shapes: Shape[] = []
      const solid = document.querySelectorAll('[data-solid], [data-walker], [data-solid] [role="menu"], [data-solid] [role="listbox"], [data-solid] [data-popover], body > :not(#root):not(script)')
      for (const element of solid) {
        const r = element.getBoundingClientRect()
        if (r.width > 0 && r.height > 0 && getComputedStyle(element).visibility !== 'hidden') {
          shapes.push({ x: Math.floor(r.left), y: Math.floor(r.top), width: Math.ceil(r.width), height: Math.ceil(r.height) })
        }
      }
      const now = JSON.stringify(shapes)
      if (now !== last) { last = now; host.shapes(shapes) }
    }
    look()
    const timer = window.setInterval(look, SHAPES_EVERY_MS)
    return () => window.clearInterval(timer)
  }, [])
}
