import { Component, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { CheckCircle2, Crop, EyeOff, Footprints, MessageCircle, MessageCircleQuestion, Newspaper, ScreenShareOff, Settings, Square, X, type LucideIcon } from 'lucide-react'
import { CraftBotMascot } from '@mascot'
import { ApprovalCard } from '../components/Chat/ApprovalCard'
import { Chat } from '../components/Chat/Chat'
import { QuestionCard } from '../components/Chat/QuestionCard'
import { AttachmentDisplay, Button, IconButton, MarkdownContent } from '../components/ui'
import { useWebSocket } from '../contexts/WebSocketContext'
import { frameworkRoute } from '../features/agentApps/frameworkIdentity'
import { useFrameworkRequests } from '../features/agentApps/FrameworkRequestFeedback'
import { changeDesktopMascot, type DesktopMascotState, type MascotSize } from '../features/desktopMascot/state'
import { usePersistedState } from '../hooks'
import { SettingsSegmented, SettingsToggle } from '../pages/Settings/SettingsLayout'
import { getSocketClient } from '../store/socket/socketInstance'
import { useAppDispatch, useAppSelector } from '../store/hooks'
import { selectChatSessions, selectMainSession } from '../store/selectors/sessions'
import { selectConnected } from '../store/selectors/connection'
import { selectLastMessageIdBySession, selectSessionHistoryStatus } from '../store/selectors/messages'
import { transferDraft } from '../store/slices/chatInputSlice'
import { UI_STATE } from '../store/uiState'
import type { ChatMessage, SessionInfo } from '../types'
import { host } from './bridge'
import { ChatPicker } from './ChatPicker'
import { consentSettled } from './consents'
import type { AppConsent, Notice } from './notices'
import styles from './Desktop.module.css'

/** Show a page of CraftBot: its window, or a browser tab. */
const openCraftBot = (path: string) => getSocketClient().send('desktop_open', { path })
const chatRoute = (sessionId: string) => (sessionId === 'main' ? '/' : `/session/${sessionId}`)

const useSessionTitle = () => {
  const { t } = useTranslation('desktop')
  return (session?: SessionInfo) => (!session || session.type === 'main' ? t('ask.main') : session.title || t('ask.newChat'))
}

function Bubble({ title, onClose, extra, children }: { title: ReactNode; onClose: () => void; extra?: ReactNode; children: ReactNode }) {
  const { t } = useTranslation('desktop')
  return <>
    <header className={styles.top}>
      <span className={styles.title}>{title}</span>
      {extra}
      <IconButton icon={<X size={14} />} size="sm" variant="ghost" tooltip={t('close')} aria-label={t('close')} onClick={onClose} />
    </header>
    <div className={styles.content}>{children}</div>
  </>
}

/** An error in a bubble stays in that bubble. Without this React takes the
 *  whole page away, and the mascot with it. `what` is what the bubble shows:
 *  the next one starts anew. */
export class BubbleGuard extends Component<{ what: string; onClose: () => void; children: ReactNode }, { what: string; failed: boolean }> {
  state = { what: this.props.what, failed: false }
  static getDerivedStateFromError() { return { failed: true } }
  static getDerivedStateFromProps({ what }: { what: string }, state: { what: string }) { return what === state.what ? null : { what, failed: false } }
  render() { return this.state.failed ? <FailedBubble onClose={this.props.onClose} /> : this.props.children }
}

function FailedBubble({ onClose }: { onClose: () => void }) {
  const { t } = useTranslation('common')
  return <Bubble title="" onClose={onClose}><p role="alert">{t('status.somethingWentWrong')}</p></Bubble>
}

// ── What it says ─────────────────────────────────────────────────────

function Said({ message }: { message: ChatMessage }) {
  const { openFile, openFolder } = useWebSocket()
  return <>
    {message.content?.trim() && <MarkdownContent content={message.content} />}
    {!!message.attachments?.length && <AttachmentDisplay attachments={message.attachments} onOpenFile={openFile} onOpenFolder={openFolder} />}
  </>
}

function Choices({ message }: { message: ChatMessage }) {
  const { sendOptionClick } = useWebSocket()
  return <div className={styles.row}>
    {message.options?.map(option => <Button key={option.value} size="sm" variant="secondary" onClick={() => {
      if (option.value === 'open_settings_model') openCraftBot('/settings?tab=model')
      else sendOptionClick(option.value, message.messageId, message.sessionId)
    }}>{option.label}</Button>)}
  </div>
}

function MessageActions({ sessionId, onReply, onDone, model }: { sessionId: string; onReply: () => void; onDone: () => void; model?: boolean }) {
  const { t } = useTranslation('desktop')
  return <div className={styles.row}>
    {model
      ? <Button size="sm" onClick={() => { openCraftBot('/settings?tab=model'); onDone() }}>{t('modelSettings')}</Button>
      : <Button size="sm" variant="secondary" onClick={onReply}>{t('reply')}</Button>}
    <Button size="sm" variant="secondary" onClick={() => { openCraftBot(chatRoute(sessionId)); onDone() }}>{t('openChat')}</Button>
  </div>
}

function ConsentBubble({ app, onClose }: { app: AppConsent; onClose: () => void }) {
  const { t } = useTranslation(['desktop', 'agentapp'])
  const requests = useFrameworkRequests(app.path, app.appId, true)
  const { status } = requests
  // Decided here or on the app's page, or the app took its request back.
  const settled = !!status && !status.needsReview
  useEffect(() => { if (settled) consentSettled(app.path) }, [settled, app.path])
  return <Bubble title={app.name} onClose={onClose}>
    <h4 className={styles.heading}>{t('desktop:allow.title', { app: app.name })}</h4>
    {!!status?.requests?.length && <ul className={styles.list}>{status.requests.map(name => <li key={name}>{name.replace(/_/g, ' ')}</li>)}</ul>}
    {requests.error && <p role="alert" className={styles.error}>{requests.error}</p>}
    <div className={styles.row}>
      <Button size="sm" loading={requests.busy} disabled={!status || !requests.connected} onClick={() => void requests.choose(true)}>{t('agentapp:triggerConsent.allow')}</Button>
      <Button size="sm" variant="secondary" disabled={!status || requests.busy || !requests.connected} onClick={() => void requests.choose(false)}>{t('agentapp:triggerConsent.decline')}</Button>
    </div>
  </Bubble>
}

export function NoticeBubble({ notice, onClose, onReply }: { notice: Notice; onClose: () => void; onReply: (sessionId: string) => void }) {
  const { sendQuestionAnswer } = useWebSocket()
  const title = useSessionTitle()
  const session = useAppSelector(state => state.sessions.sessions.find(s => s.id === notice.sessionId))
  const { message, consent, approval } = notice
  if (consent) return <ConsentBubble app={consent} onClose={onClose} />
  if (approval) return <Bubble title={title(session)} onClose={onClose}>
    <div className={styles.questions}><ApprovalCard request={approval} sessionLabel={null} /></div>
  </Bubble>
  if (!message || !notice.sessionId) return null
  const sessionId = notice.sessionId
  const asks = !!message.questions?.length
  return <Bubble title={title(session)} onClose={onClose}>
    <Said message={message} />
    {asks && <div className={styles.questions}>
      <QuestionCard messageId={message.messageId} questions={message.questions!} response={message.questionResponse}
        onSend={(id, answers) => sendQuestionAnswer(id, answers, sessionId)} />
    </div>}
    {!asks && !!message.options?.length && <Choices message={message} />}
    {(!asks && notice.kind !== 'need' || message.style === 'error') &&
      <MessageActions sessionId={sessionId} onReply={() => onReply(sessionId)} onDone={onClose} model={message.style === 'error' && message.errorCategory === 'auth'} />}
  </Bubble>
}

// ── Its own panels ───────────────────────────────────────────────────

/** Give files to the message box as if they were dropped on it. */
function dropOn(box: HTMLElement | null, files: File[]) {
  const target = box?.querySelector('textarea')
  if (!target || !files.length) return
  const dataTransfer = new DataTransfer()
  files.forEach(file => dataTransfer.items.add(file))
  target.dispatchEvent(new DragEvent('drop', { bubbles: true, cancelable: true, dataTransfer }))
}

export function AskBubble({ sessionId, asked, within, files, onSession, onClose, onSent, onSnip }: {
  sessionId: string
  /** Another one each time the user asks for the box. */
  asked: object
  /** See ChatPicker. */
  within: { top: number; bottom: number }
  /** Dropped on the mascot. */
  files: File[]
  onSession: (sessionId: string) => void
  onClose: () => void
  onSent: () => void
  /** While the user marks a part of the screen the mascot is out of the way. */
  onSnip: (busy: boolean) => void
}) {
  const { t } = useTranslation('desktop')
  const dispatch = useAppDispatch()
  const box = useRef<HTMLDivElement>(null)

  useEffect(() => { dropOn(box.current, files) }, [files])
  // The program gives this window the keyboard a moment after the click.
  useEffect(() => {
    const timer = window.setTimeout(() => box.current?.querySelector('textarea')?.focus(), 80)
    return () => window.clearTimeout(timer)
  }, [sessionId, asked])

  // Sent: the message is in the chat, and the mascot goes to work.
  const openedAt = useRef(Date.now() / 1000)
  const sent = useAppSelector(state => {
    const items = state.messages.bySession[sessionId]?.items
    const last = items?.[items.length - 1]
    return !!last && last.style === 'user' && !!last.clientId && last.timestamp >= openedAt.current
  })
  useEffect(() => { if (sent) onSent() }, [sent, onSent])

  const snip = async () => {
    onSnip(true)
    const png = await host.snip()
    onSnip(false)
    if (!png) return
    const bytes = Uint8Array.from(atob(png), c => c.charCodeAt(0))
    dropOn(box.current, [new File([bytes], `${t('ask.partName')}.png`, { type: 'image/png' })])
  }

  const pick = (id: string) => {
    if (id === sessionId) { box.current?.querySelector('textarea')?.focus(); return }
    dispatch(transferDraft({ from: sessionId, to: id }))
    onSession(id)
  }
  return <Bubble title={<ChatPicker value={sessionId} within={within} onPick={pick} />} onClose={onClose}
    extra={<IconButton icon={<Crop size={14} />} size="sm" variant="ghost" tooltip={t('ask.part')} aria-label={t('ask.part')} onClick={() => void snip()} />}>
    <div ref={box} className={styles.composer}><Chat sessionId={sessionId} composerOnly approvals={false} placeholder={t('ask.placeholder')} /></div>
  </Bubble>
}

export function ChatsBubble({ needy, onChat, onNew, onClose }: { needy: ReadonlySet<string>; onChat: (sessionId: string) => void; onNew: () => void; onClose: () => void }) {
  const { t } = useTranslation('desktop')
  const { stopSession } = useWebSocket()
  const title = useSessionTitle()
  const main = useAppSelector(selectMainSession)
  const chats = useAppSelector(selectChatSessions)
  const running = useAppSelector(state => state.agent.runStateBySession)
  const last = useAppSelector(selectLastMessageIdBySession)
  const [seen] = usePersistedState(UI_STATE.chat.lastSeenMessageIds)
  const rows = useMemo(() => {
    const all = [...(main ? [main] : []), ...chats]
    const rank = (chat: SessionInfo) => (needy.has(chat.id) ? 0 : running[chat.id] ? 1 : 2)
    return [...all].sort((a, b) => rank(a) - rank(b)).slice(0, 7)
  }, [main, chats, needy, running])
  return <Bubble title={t('menu.chats')} onClose={onClose}>
    <div className={styles.rows}>
      {rows.map(chat => {
        const works = !!running[chat.id]
        const unread = !!last[chat.id] && last[chat.id] !== seen[chat.id]
        return <div key={chat.id} className={styles.item}>
          <button type="button" className={styles.itemName} onClick={() => onChat(chat.id)}>
            <i className={`${styles.dot} ${works || needy.has(chat.id) ? styles.dotBusy : unread ? styles.dotNew : ''}`} aria-hidden="true" />
            <span>{title(chat)}</span>
          </button>
          {needy.has(chat.id) ? <small>{t('chats.needsYou')}</small> : works && <small>{t('chats.working')}</small>}
          {works && <IconButton icon={<Square size={11} fill="currentColor" />} size="sm" variant="ghost" tooltip={t('chats.stop')} aria-label={t('chats.stop')} onClick={() => stopSession(chat.id)} />}
        </div>
      })}
      <div className={styles.item}><button type="button" className={styles.itemName} onClick={onNew}><i className={styles.dot} aria-hidden="true" /><span>{t('ask.newChat')}</span></button></div>
    </div>
  </Bubble>
}

/** The newest thing said in a chat, to answer or to open. */
export function ChatBubble({ sessionId, onReply, onClose }: { sessionId: string; onReply: () => void; onClose: () => void }) {
  const { t } = useTranslation(['desktop', 'common'])
  const { sendQuestionAnswer, requestChatHistory } = useWebSocket()
  const title = useSessionTitle()
  const session = useAppSelector(state => state.sessions.sessions.find(s => s.id === sessionId))
  // CraftBot sends only the newest messages of all chats by itself.
  const connected = useAppSelector(selectConnected)
  const history = useAppSelector(state => selectSessionHistoryStatus(state, sessionId))
  useEffect(() => { if (connected && history === 'unfetched') requestChatHistory(sessionId) }, [connected, history, requestChatHistory, sessionId])
  const message = useAppSelector(state => {
    const items = state.messages.bySession[sessionId]?.items ?? []
    return [...items].reverse().find(m => m.style === 'agent' || m.style === 'error')
  })
  return <Bubble title={title(session)} onClose={onClose}>
    {message ? <Said message={message} /> : <p className={styles.quiet}>{t(history === 'fetched' ? 'desktop:chats.empty' : 'common:status.loading')}</p>}
    {!!message?.questions?.length && !message.questionResponse && <div className={styles.questions}>
      <QuestionCard messageId={message.messageId} questions={message.questions} onSend={(id, answers) => sendQuestionAnswer(id, answers, sessionId)} />
    </div>}
    <MessageActions sessionId={sessionId} onReply={onReply} onDone={onClose} />
  </Bubble>
}

export function AppsBubble({ onClose }: { onClose: () => void }) {
  const { t } = useTranslation('desktop')
  const apps = useAppSelector(state => state.agentApp.framework.apps)
  return <Bubble title={t('menu.apps')} onClose={onClose}>
    {apps.length ? <div className={styles.rows}>{apps.map(app => <div key={app.path} className={styles.item}>
      <button type="button" className={styles.itemName} onClick={() => { openCraftBot(frameworkRoute(app.path, app.id)); onClose() }}>
        <i className={`${styles.dot} ${app.status === 'running' ? styles.dotNew : ''}`} aria-hidden="true" /><span>{app.name}</span>
      </button>
      <small>{t(app.status === 'running' ? 'apps.running' : 'apps.stopped')}</small>
    </div>)}</div> : <p className={styles.quiet}>{t('apps.empty')}</p>}
  </Bubble>
}

const HOUR_MS = 3_600_000
function tomorrow(): number {
  const day = new Date()
  day.setDate(day.getDate() + 1)
  day.setHours(7, 0, 0, 0)
  return day.getTime()
}

export function QuietBubble({ quiet, onQuiet, onClose }: { quiet: boolean; onQuiet: (until: number) => void; onClose: () => void }) {
  const { t } = useTranslation('desktop')
  const choose = (until: number) => { onQuiet(until); onClose() }
  return <Bubble title={t('menu.quiet')} onClose={onClose}>
    <div className={styles.rows}>
      <button type="button" className={styles.choice} onClick={() => choose(Date.now() + HOUR_MS)}>{t('quiet.hour')}</button>
      <button type="button" className={styles.choice} onClick={() => choose(tomorrow())}>{t('quiet.tomorrow')}</button>
      <button type="button" className={styles.choice} onClick={() => choose(Number.MAX_SAFE_INTEGER)}>{t('quiet.end')}</button>
      {quiet && <button type="button" className={styles.choice} onClick={() => choose(0)}>{t('quiet.off')}</button>}
    </div>
  </Bubble>
}

/** The mascot itself, as tall as the choice makes it look. */
const SIZES: [MascotSize, number][] = [['small', 28], ['medium', 40], ['large', 54]]
const SPEAKS = [['need', 'speaksNeed', MessageCircleQuestion], ['done', 'speaksDone', CheckCircle2], ['news', 'speaksNews', Newspaper]] as const

export function SettingsBubble({ settings, onHide, onClose }: { settings: DesktopMascotState; onHide: () => void; onClose: () => void }) {
  const { t } = useTranslation(['desktop', 'settings', 'common'])
  const speaks = SPEAKS.map(([value, text, Icon]) => ({ value, label: t(`settings:general.desktop.${text}`), icon: <Icon size={16} aria-hidden="true" /> }))
  const row = (Icon: LucideIcon, label: string, control: ReactNode, now?: string) => <div className={styles.setting}>
    <Icon size={16} aria-hidden="true" /><span>{label}{now && <small>{now}</small>}</span>{control}
  </div>
  return <Bubble title={t('desktop:menu.settings')} onClose={onClose}>
    {settings.saveFailed && <p role="alert" className={styles.error}>{t('common:status.saveFailed')}</p>}
    <div className={styles.sizes}>
      <SettingsSegmented label={t('desktop:settings.size')} value={settings.size} onChange={size => changeDesktopMascot({ size })}
        options={SIZES.map(([value, size]) => ({ value, label: t(`desktop:settings.${value}`), icon: <CraftBotMascot state="resting" size={size} animated={false} /> }))} />
    </div>
    <div className={styles.settings}>
      {row(MessageCircle, t('settings:general.desktop.speaks'),
        <SettingsSegmented label={t('settings:general.desktop.speaks')} value={settings.speaks} options={speaks} onChange={speaks => changeDesktopMascot({ speaks })} />,
        speaks.find(option => option.value === settings.speaks)?.label)}
      {row(Footprints, t('desktop:settings.walks'),
        <SettingsToggle label={t('desktop:settings.walks')} checked={settings.walks} onChange={walks => changeDesktopMascot({ walks })} />)}
      {row(ScreenShareOff, t('settings:general.desktop.private'),
        <SettingsToggle label={t('settings:general.desktop.private')} checked={settings.private} onChange={isPrivate => changeDesktopMascot({ private: isPrivate })} />)}
    </div>
    <div className={styles.ends}>
      <Button size="sm" variant="secondary" icon={<EyeOff size={14} />} onClick={onHide}>{t('desktop:menu.hide')}</Button>
      <Button size="sm" variant="secondary" icon={<Settings size={14} />} onClick={() => { openCraftBot('/settings?tab=general'); onClose() }}>{t('desktop:settings.all')}</Button>
    </div>
  </Bubble>
}

export function ByeBubble({ onClose }: { onClose: () => void }) {
  const { t } = useTranslation('desktop')
  const [title] = useState(() => t('menu.hide'))
  return <Bubble title={title} onClose={onClose}><p>{t('bye')}</p></Bubble>
}
