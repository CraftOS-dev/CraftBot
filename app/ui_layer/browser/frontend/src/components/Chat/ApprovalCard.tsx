import { useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useLocation, useNavigate } from 'react-router-dom'
import { ArrowRight, Clock, Mail, ShieldAlert } from 'lucide-react'
import { Button } from '../ui'
import { useToast } from '../../contexts/ToastContext'
import { formatList } from '../../i18n/format'
import { useAppSelector } from '../../store/hooks'
import { getSocketClient } from '../../store/socket/socketInstance'
import type { ApprovalDecision, ApprovalRequest, SecurityEffect } from '../../store/slices/securitySlice'
import styles from './ApprovalCard.module.css'

const MAIN_SESSION_ID = 'main'
/** Inputs longer than this many lines start collapsed. */
const INPUT_PREVIEW_LINES = 8
const EFFECTS: SecurityEffect[] = ['execute', 'write_files', 'send_external', 'change_agent', 'use_credentials']

const isEffect = (value: string): value is SecurityEffect => (EFFECTS as string[]).includes(value)

/** Actions that send an email: their card shows the email, not raw inputs. */
const EMAIL_ACTIONS = new Set(['send_gmail'])

const isEmail = ({ action_name, inputs }: ApprovalRequest): boolean =>
  EMAIL_ACTIONS.has(action_name) && typeof inputs?.subject === 'string' && typeof inputs?.body === 'string'

/** An email waiting to be sent. Every other input the agent set (cc, bcc,
 *  attachments, ...) gets a row too, so nothing is sent unseen. */
function EmailDraft({ inputs }: { inputs: Record<string, unknown> }) {
  const { t } = useTranslation('chat')
  const { to, subject, body, ...rest } = inputs
  const others = Object.entries(rest).filter(([, value]) =>
    Array.isArray(value) ? value.length > 0 : value !== null && value !== undefined && value !== '' && value !== false)
  return (
    <div className={styles.email}>
      <dl className={styles.emailFields}>
        <dt>{t('approval.email.to')}</dt>
        <dd>{to ? String(to) : t('approval.email.yourself')}</dd>
        {others.map(([name, value]) => [
          <dt key={`${name}-name`}>{name}</dt>,
          <dd key={name}>{typeof value === 'object' ? JSON.stringify(value) : String(value)}</dd>,
        ])}
        <dt>{t('approval.email.subject')}</dt>
        <dd className={styles.emailSubject}>{String(subject)}</dd>
      </dl>
      <div className={styles.emailBody}>{String(body)}</div>
    </div>
  )
}

// "4:05"
function formatCountdown(seconds: number): string {
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`
}

/** The current time, updated every second while mounted. */
function useNow(): number {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(timer)
  }, [])
  return now
}

/**
 * Approval cards above the chat composer (Settings → Security, Auto mode off).
 *
 * Shows every pending request of `sessionId`. The main chat also shows
 * requests whose session is not a chat the sidebar knows, so none can wait
 * unseen; requests of other chats get a one-line pointer instead. A card
 * leaves when the backend reports the request resolved (answered here, in
 * another window or the terminal, timed out or cancelled).
 */
export function ApprovalCards({ sessionId }: { sessionId: string }) {
  const { t } = useTranslation(['chat', 'nav'])
  const navigate = useNavigate()
  const approvals = useAppSelector(state => state.security.approvals)
  const sessions = useAppSelector(state => state.sessions.sessions)

  const { shown, elsewhere } = useMemo(() => {
    const known = new Set(sessions.map(s => s.id))
    known.add(MAIN_SESSION_ID)
    const shown: ApprovalRequest[] = []
    const elsewhere = new Map<string, number>()
    const ordered = [...approvals].sort((a, b) => a.created_at - b.created_at)
    for (const request of ordered) {
      if (request.session_id === sessionId) shown.push(request)
      else if (!known.has(request.session_id)) {
        if (sessionId === MAIN_SESSION_ID) shown.push(request)
      } else elsewhere.set(request.session_id, (elsewhere.get(request.session_id) ?? 0) + 1)
    }
    return { shown, elsewhere }
  }, [approvals, sessions, sessionId])

  if (shown.length === 0 && elsewhere.size === 0) return null

  const sessionTitle = (id: string) => {
    if (id === MAIN_SESSION_ID) return t('nav:items.main')
    return sessions.find(s => s.id === id)?.title || t('chat:approval.unknownSession')
  }

  return (
    <div className={styles.stack}>
      {[...elsewhere].map(([id, count]) => (
        <div key={id} className={styles.elsewhere} role="status">
          <ShieldAlert size={14} className={styles.icon} />
          <span className={styles.elsewhereText}>
            {t('chat:approval.waitingIn', { count, session: sessionTitle(id) })}
          </span>
          <button
            type="button"
            className={styles.elsewhereOpen}
            onClick={() => navigate(id === MAIN_SESSION_ID ? '/' : `/session/${encodeURIComponent(id)}`)}
          >
            {t('chat:approval.open')}
            <ArrowRight size={12} />
          </button>
        </div>
      ))}
      {shown.map(request => (
        <ApprovalCard
          key={request.id}
          request={request}
          sessionLabel={request.session_id === sessionId ? null : sessionTitle(request.session_id)}
        />
      ))}
    </div>
  )
}

/** The chat a request's card shows in: its own chat, or the main chat for a
 *  session the sidebar does not know (as ApprovalCards decides). */
function chatPathFor(sessionId: string, known: Set<string>): string {
  if (sessionId !== MAIN_SESSION_ID && known.has(sessionId)) {
    return `/session/${encodeURIComponent(sessionId)}`
  }
  return '/'
}

/**
 * Tells the user about an approval that arrives while its chat is not on
 * screen (Settings, the dashboard, another chat): a notice with Open, kept
 * until the request ends. Mounted once, app-wide.
 */
export function ApprovalNotices() {
  const { t } = useTranslation(['chat'])
  const navigate = useNavigate()
  const location = useLocation()
  const { showToast, dismissToastKey } = useToast()
  const approvals = useAppSelector(state => state.security.approvals)
  const sessions = useAppSelector(state => state.sessions.sessions)
  // Request id -> the chat its card shows in, for requests already noticed.
  const noticed = useRef(new Map<string, string>())

  useEffect(() => {
    const known = new Set(sessions.map(s => s.id))
    const pending = new Set(approvals.map(a => a.id))
    for (const request of approvals) {
      if (noticed.current.has(request.id)) continue
      const path = chatPathFor(request.session_id, known)
      noticed.current.set(request.id, path)
      if (location.pathname === path) continue  // its card is on screen
      showToast('warning', t('chat:approval.waitingNotice', { action: request.action_display_name || request.action_name }), undefined, {
        key: `approval-${request.id}`,
        sticky: true,
        actions: [{ label: t('chat:approval.open'), onClick: () => navigate(path) }],
      })
    }
    for (const [id, path] of [...noticed.current]) {
      if (!pending.has(id)) {
        noticed.current.delete(id)
        dismissToastKey(`approval-${id}`)
      } else if (location.pathname === path) {
        dismissToastKey(`approval-${id}`)  // the user went to its card
      }
    }
  }, [approvals, sessions, location.pathname, showToast, dismissToastKey, navigate, t])

  return null
}

interface ApprovalCardProps {
  request: ApprovalRequest
  /** Set when the request belongs to another session than the open chat. */
  sessionLabel: string | null
}

export function ApprovalCard({ request, sessionLabel }: ApprovalCardProps) {
  const { t } = useTranslation(['chat', 'common'])
  const { showToast } = useToast()
  // The answer sent; buttons stay disabled until the card is resolved away.
  const [answered, setAnswered] = useState<ApprovalDecision | null>(null)
  const [expanded, setExpanded] = useState(false)
  const now = useNow()

  const remaining = Math.max(0, Math.ceil(request.expires_at - now / 1000))
  const expired = remaining === 0
  const action = request.action_display_name || request.action_name
  const email = isEmail(request)

  const inputsText = useMemo(() => JSON.stringify(request.inputs ?? {}, null, 2), [request.inputs])
  const lines = inputsText.split('\n')
  const isLong = lines.length > INPUT_PREVIEW_LINES
  const hasInputs = Object.keys(request.inputs ?? {}).length > 0

  let reason: string | null
  if (request.reason === 'risky_command') {
    reason = t('chat:approval.risky', { detail: request.reason_detail })
  } else if (request.reason === 'untrusted_content') {
    reason = request.reason_detail
      ? t('chat:approval.untrusted', { detail: request.reason_detail })
      : t('chat:approval.untrustedNoDetail')
  } else {
    const effects = request.effects.filter(isEffect).map(effect => t(`chat:approval.effects.${effect}`))
    reason = effects.length > 0 ? t('chat:approval.highRisk', { effects: formatList(effects) }) : null
  }

  const answer = (decision: ApprovalDecision) => {
    if (answered || expired) return
    setAnswered(decision)
    // Not queued for a reconnect: by then the request may be gone or have a
    // new card, and an old answer must not land on it.
    const sent = getSocketClient().sendNow('security_approval_response', { id: request.id, decision })
    if (!sent) {
      setAnswered(null)
      showToast('error', t('chat:approval.notConnected'))
    }
  }

  const disabled = answered !== null || expired
  const sessionHint = request.grant_scope === 'command'
    ? t('chat:approval.allowSessionHintCommand')
    : request.grant_scope === 'files'
      ? t('chat:approval.allowSessionHintFiles')
      : t('chat:approval.allowSessionHint', { action })

  return (
    <div
      className={styles.box}
      role="region"
      aria-label={t('chat:approval.aria')}
      onClickCapture={event => {
        // The next card can move under the pointer between clicks; only the
        // first click of a sequence acts (keyboard clicks have detail 0).
        if (event.detail > 1) event.stopPropagation()
      }}
    >
      <div className={styles.header}>
        {email ? <Mail size={14} className={styles.icon} /> : <ShieldAlert size={14} className={styles.icon} />}
        <span className={styles.title}>{email ? t('chat:approval.email.title') : t('chat:approval.title', { action })}</span>
        {sessionLabel && (
          <span className={styles.sessionBadge} title={request.session_id}>
            {t('chat:approval.inSession', { session: sessionLabel })}
          </span>
        )}
        <span className={`${styles.countdown} ${remaining <= 30 ? styles.countdownUrgent : ''}`} aria-live="off">
          <Clock size={12} />
          {expired
            ? t('chat:approval.expired')
            : t('chat:approval.expiresIn', { time: formatCountdown(remaining) })}
        </span>
      </div>

      {/* That an email goes out is plain from the card; any other reason is not. */}
      {reason && !(email && request.reason === 'high_risk') && <p className={styles.reason}>{reason}</p>}

      {email && <EmailDraft inputs={request.inputs} />}
      {hasInputs && !email && (
        <div className={styles.inputs}>
          <span className={styles.inputsLabel}>{t('chat:approval.inputs')}</span>
          <pre className={`${styles.inputsBlock} ${expanded ? styles.inputsExpanded : ''}`}>
            {isLong && !expanded ? `${lines.slice(0, INPUT_PREVIEW_LINES).join('\n')}\n…` : inputsText}
          </pre>
          {isLong && (
            <button type="button" className={styles.moreToggle} onClick={() => setExpanded(v => !v)}>
              {expanded
                ? t('chat:approval.showLess')
                : t('chat:approval.showAll', { count: lines.length })}
            </button>
          )}
        </div>
      )}

      <div className={styles.actions}>
        <Button variant="primary" size="sm" onClick={() => answer('allow_once')} disabled={disabled}
          loading={answered === 'allow_once'}>
          {email ? t('chat:approval.email.send') : t('chat:approval.allowOnce')}
        </Button>
        {/* Each email is read before it is sent. */}
        {!email && <Button variant="secondary" size="sm" onClick={() => answer('allow_session')} disabled={disabled}
          loading={answered === 'allow_session'} title={sessionHint}>
          {t('chat:approval.allowSession')}
        </Button>}
        <Button variant="secondary" size="sm" className={styles.deny} onClick={() => answer('deny')} disabled={disabled}
          loading={answered === 'deny'}>
          {email ? t('chat:approval.email.discard') : t('chat:approval.deny')}
        </Button>
      </div>
    </div>
  )
}
