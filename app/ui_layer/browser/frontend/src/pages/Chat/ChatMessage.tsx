import { ReferenceChip } from "../../components/References/ReferenceChip"
import { ReplyReference } from "../../components/References/ReplyReference"
import { useWebSocket } from "../../contexts/WebSocketContext"
import React, { memo, useState, useRef, useEffect, useMemo } from 'react'
import { useTranslation } from 'react-i18next'
import { Copy, Check, GitFork, Reply, ChevronRight } from 'lucide-react'
import { MarkdownContent, AttachmentDisplay, AttachmentPreviewModal, IconButton } from '../../components/ui'
import type { AttachmentPreviewItem } from '../../components/ui/AttachmentPreviewModal'
import type { ChatMessage as ChatMessageType, CardAnswer, QuestionAnswer } from '../../types'
import { usePersistedState } from '../../hooks'
import { useAppSelector } from '../../store/hooks'
import { selectAgentProfilePictureUrl } from '../../store/selectors/agent'
import { UI_STATE } from '../../store/uiState'
import { getErrorCategoryStyle } from '../../constants/errorCategories'
import { formatTime } from '../../i18n/format'
import styles from './ChatPage.module.css'
import { OutputReference } from '../../components/ChatWorkspace/OutputReference'
import { QuestionCard } from '../../components/Chat/QuestionCard'
import { ChatCard } from '../../components/Chat/ChatCard'
import { quoteSourceProps } from '../../features/quote'

interface ChatMessageProps {
  message: ChatMessageType
  onOpenFile: (path: string) => void
  onOpenFolder: (path: string) => void
  onOptionClick?: (value: string, messageId: string) => void
  /** Send the answers to the set of questions an agent message asks. */
  onQuestionSend?: (messageId: string, answers: QuestionAnswer[]) => void
  /** The user picked an option on a card. */
  onCardChoose?: (option: string) => void
  /** The user pressed a button that acts on a card (Send on an email). */
  onCardAnswer?: (cardId: string, answer: CardAnswer) => void
  /** A card's answer that goes to the agent as the user's message. */
  onCardSay?: (text: string) => void
  /** Hover Reply on agent bubbles: quote this message's text in the next send. */
  onReply?: (text: string) => void
  /** Hover Fork on user bubbles: a copy of the chat before the message, with
   *  its own text and the agent text it quoted back in the input. */
  onFork?: (message: ChatMessageType, text: string, quoted: string | null) => void
  /** A click on the reference to the message this one replied to: bring
   *  that message into view. Given this message's id and the quoted text. */
  onShowReplied?: (replyingMessageId: string, quoted: string) => void
  /** A reply's reference has just pointed here: the bubble lights up briefly. */
  highlighted?: boolean
}

// Reply context marker appended by the backend to a replying user
// message. The user bubble strips it and shows the quoted agent
// message as a reference above the user's text instead.
const REPLY_MARKER = '[REPLYING TO PREVIOUS AGENT MESSAGE]:'

function parseReplyContext(content: string): { userMessage: string; replyContext: string | null } {
  const markerIndex = content.indexOf(REPLY_MARKER)
  if (markerIndex === -1) {
    return { userMessage: content, replyContext: null }
  }
  const userMessage = content.slice(0, markerIndex).trim()
  const replyContext = content.slice(markerIndex + REPLY_MARKER.length).trim()
  return { userMessage, replyContext }
}

function RetrySubmission({ clientId }: { clientId: string }) {
  const { retryMessage, editMessage } = useWebSocket()
  const { t } = useTranslation('chat')
  return <><button type="button" onClick={() => retryMessage(clientId)}>{t('references.retry')}</button> <button type="button" onClick={() => editMessage(clientId)}>{t('references.edit')}</button></>
}

export const ChatMessageItem = memo(function ChatMessageItem({
  message,
  onOpenFile,
  onOpenFolder,
  onOptionClick,
  onQuestionSend,
  onCardChoose,
  onCardAnswer,
  onCardSay,
  onReply,
  onFork,
  onShowReplied,
  highlighted,
}: ChatMessageProps) {
  const { t } = useTranslation(['chat', 'common'])
  const [isHovered, setIsHovered] = useState(false)
  const [copied, setCopied] = useState(false)
  // Disclosure for message.details (e.g. the raw body of an incoming
  // integration message behind the "📩 Incoming …" stub). Persisted per
  // message: rows unmount on navigation and when scrolled out of the
  // virtualized list.
  const [detailsExpanded, setDetailsExpanded] = usePersistedState(
    UI_STATE.chat.messageDetailsExpanded(message.messageId),
  )
  const [previewAttachment, setPreviewAttachment] = useState<AttachmentPreviewItem | null>(null)
  // The selection is owned by the message prop (the single source of truth).
  // The ref is a one-shot guard to suppress double-dispatch between the click
  // and the next render cycle, and is re-synced whenever the prop changes so
  // it can't be out of step after virtualizer remounts or WS state replays.
  const selected = message.optionSelected ?? null
  const dispatchLockRef = useRef(!!selected)
  useEffect(() => {
    dispatchLockRef.current = !!selected
  }, [selected])
  const agentProfilePictureUrl = useAppSelector(selectAgentProfilePictureUrl)

  const canCopy = message.style === 'user' || message.style === 'agent'

  // Reply and quoting a selection are offered on agent bubbles, except ones
  // presenting options that require an explicit choice via the option buttons.
  const hasPendingOptions = !!(message.options && message.options.length > 0)
  const canReply = message.style === 'agent' && !!onReply && !hasPendingOptions

  // A message still on its way has no stored row to fork at.
  const canFork = message.style === 'user' && !!onFork && !message.pending && !message.submissionError

  // User messages that replied to an agent bubble carry the quoted
  // original after REPLY_MARKER — split it out for the callout.
  const { userMessage, replyContext } = useMemo(() => {
    if (message.style === 'user') {
      return parseReplyContext(message.content)
    }
    return { userMessage: message.content, replyContext: null }
  }, [message.content, message.style])

  const handleReply = (e: React.MouseEvent) => {
    e.stopPropagation()
    if (!canReply) return
    onReply?.(message.content)
  }

  const handleCopy = (e: React.MouseEvent) => {
    e.stopPropagation()
    // For user messages strip the [REPLYING TO ...] marker so the
    // clipboard only contains what the user actually typed.
    const text = message.style === 'user' ? userMessage : message.content
    navigator.clipboard.writeText(text).catch(() => {})
    setCopied(true)
    setTimeout(() => setCopied(false), 1500)
  }

  const isAgent = message.style === 'agent'
  // A card comes with its message; an output takes the message's place.
  const card = isAgent && message.uiArtifact?.closed ? message.uiArtifact.card : undefined
  const output = card ? undefined : message.uiArtifact
  const errorStyle = message.style === 'error' ? getErrorCategoryStyle(message.errorCategory) : null
  const ErrorIcon = errorStyle?.icon

  const bubbleContainer = (
    <div className={styles.messageBubbleContainer}>
      <div className={`${styles.message} ${styles[message.style]} ${message.pending ? styles.pending : ''} ${message.streaming ? styles.streaming : ''} ${highlighted ? styles.pointedAt : ''}`}>
        <div className={styles.messageHeader}>
          <span className={styles.sender}>
            {ErrorIcon && (
              <ErrorIcon
                size={14}
                className={styles.errorCategoryIcon}
                style={{ color: `var(${errorStyle.colorVar})` }}
              />
            )}
            {message.sender}
          </span>
          <span className={styles.timestamp}>
            {formatTime(new Date(message.timestamp * 1000), { hour: 'numeric', minute: '2-digit' })}
          </span>
        </div>
        {/* What the message refers to, above its text: the agent message
            it replied to, and any chat or Agent App it points at. */}
        {(replyContext || (message.references && message.references.length > 0)) && (
          <div className={`${styles.messageReferences} ${userMessage.trim() === '' ? styles.messageReferencesOnly : ''}`}>
            {replyContext && <ReplyReference content={replyContext} onOpen={() => onShowReplied?.(message.messageId, replyContext)} />}
            {message.references?.map(reference => (
              <ReferenceChip key={`${reference.kind}:${reference.targetId}`} reference={reference} inMessage />
            ))}
          </div>
        )}
        <div className={styles.messageContent} {...(canReply ? quoteSourceProps : {})}>
          {(!isAgent || !output || userMessage.trim() !== output.title.trim()) && <MarkdownContent content={userMessage} streaming={message.streaming} />}
          {isAgent && output && <OutputReference artifact={output} />}
        </div>
        {message.details && (
          <div className={styles.messageDetails}>
            <button
              className={styles.detailsToggle}
              onClick={() => setDetailsExpanded(v => !v)}
              aria-expanded={detailsExpanded}
              title={detailsExpanded ? t('chat:message.hideReceived') : t('chat:message.showReceived')}
            >
              <ChevronRight
                size={14}
                className={`${styles.detailsChevron} ${detailsExpanded ? styles.detailsChevronOpen : ''}`}
              />
              <span>{detailsExpanded ? t('chat:message.hideMessage') : t('chat:message.showMessage')}</span>
            </button>
            {detailsExpanded && (
              <div className={styles.detailsBody}>{message.details}</div>
            )}
          </div>
        )}
        {message.options && message.options.length > 0 && (
          <div className={styles.messageOptions}>
            {message.requiresChoice !== false && (
              <span className={styles.optionsPrompt}>{t('chat:message.selectResponse')}</span>
            )}
            {message.options.map((opt, index) => (
              <button
                key={opt.value}
                className={`${styles.optionButton} ${selected === opt.value ? styles['optionButton--selected'] : ''} ${selected && selected !== opt.value ? styles['optionButton--disabled'] : ''}`}
                onClick={() => {
                  if (dispatchLockRef.current) return
                  dispatchLockRef.current = true
                  if (opt.url) {
                    window.open(opt.url, '_blank', 'noopener')
                  }
                  onOptionClick?.(opt.value, message.messageId)
                }}
                disabled={!!selected}
              >
                <span className={styles.optionIndex}>{index + 1}</span>
                {opt.label}
              </button>
            ))}
          </div>
        )}
      </div>
      {card && <ChatCard id={message.uiArtifact!.id} card={card} onChoose={onCardChoose} onAnswer={onCardAnswer} onSay={onCardSay} />}
      {/* The questions the message asks, attached under its bubble. */}
      {isAgent && message.questions && message.questions.length > 0 && onQuestionSend && (
        <QuestionCard
          messageId={message.messageId}
          questions={message.questions}
          response={message.questionResponse}
          onSend={onQuestionSend}
        />
      )}
      {message.submissionError && <div role="alert">{message.submissionError} {message.clientId && <RetrySubmission clientId={message.clientId} />}</div>}
      {message.attachments && message.attachments.length > 0 && (
        <div className={styles.messageAttachments}>
          <AttachmentDisplay
            attachments={message.attachments}
            onOpenFile={onOpenFile}
            onOpenFolder={onOpenFolder}
            onPreview={(attachment, playback) => setPreviewAttachment({ ...attachment, ...playback })}
          />
        </div>
      )}
      {/* Action buttons - positioned outside the bubble (right for agent,
          left for user), stacked vertically. */}
      {isHovered && (canReply || canFork || canCopy) && (
        <div className={styles.messageActionsOutside}>
          {canReply && (
            <IconButton
              icon={<Reply size={14} />}
              variant="ghost"
              size="sm"
              onClick={handleReply}
              tooltip={t('chat:message.replyTooltip')}
            />
          )}
          {canFork && (
            <IconButton
              icon={<GitFork size={14} />}
              variant="ghost"
              size="sm"
              onClick={(e) => {
                e.stopPropagation()
                onFork?.(message, userMessage, replyContext)
              }}
              tooltip={t('chat:message.forkTooltip')}
            />
          )}
          {canCopy && (
            <IconButton
              icon={copied ? <Check size={14} /> : <Copy size={14} />}
              variant="ghost"
              size="sm"
              onClick={handleCopy}
              tooltip={copied ? t('chat:message.copiedTooltip') : t('chat:message.copyTooltip')}
            />
          )}
        </div>
      )}
    </div>
  )

  return (
    <div
      className={`${styles.messageWrapper} ${styles[message.style + 'Wrapper']} ${isAgent && output ? styles.artifactWrapper : ''} ${card || (isAgent && message.questions?.length) ? styles.questionWrapper : ''}`}
      onMouseEnter={() => setIsHovered(true)}
      onMouseLeave={() => setIsHovered(false)}
    >
      {isAgent ? (
        <div className={styles.agentContentRow}>
          <img
            className={styles.agentAvatar}
            src={agentProfilePictureUrl}
            alt=""
          />
          {bubbleContainer}
        </div>
      ) : (
        bubbleContainer
      )}
      <AttachmentPreviewModal
        isOpen={previewAttachment !== null}
        attachment={previewAttachment}
        onClose={() => setPreviewAttachment(null)}
        onOpenFile={onOpenFile}
        onOpenFolder={onOpenFolder}
      />
    </div>
  )
}, (prev, next) =>
  prev.message.messageId === next.message.messageId
  && prev.message.optionSelected === next.message.optionSelected
  && prev.message.questions === next.message.questions
  && prev.message.questionResponse === next.message.questionResponse
  && prev.onQuestionSend === next.onQuestionSend
  && prev.message.content === next.message.content
  && prev.message.details === next.message.details
  && prev.message.sessionId === next.message.sessionId
  && prev.message.uiArtifact === next.message.uiArtifact
  && prev.message.references === next.message.references
  && prev.message.submissionError === next.message.submissionError
  && prev.message.pending === next.message.pending
  && prev.message.streaming === next.message.streaming
  && prev.highlighted === next.highlighted
)
