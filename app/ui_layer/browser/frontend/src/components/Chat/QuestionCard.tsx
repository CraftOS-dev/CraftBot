import { useRef } from 'react'
import { useTranslation } from 'react-i18next'
import { ArrowUp, Check, ChevronLeft, ChevronRight } from 'lucide-react'
import { Button } from '../ui'
import { usePersistedState } from '../../hooks'
import { UI_STATE } from '../../store/uiState'
import type { AgentQuestion, QuestionAnswer, QuestionResponse } from '../../types'
import styles from './QuestionCard.module.css'

interface QuestionCardProps {
  messageId: string
  questions: AgentQuestion[]
  /** What the user did with the set; absent while it is open. */
  response?: QuestionResponse
  /** Send the set's answers, one per question (null = skipped). */
  onSend: (messageId: string, answers: QuestionAnswer[]) => void
}

/**
 * The set of questions an agent message asks, attached under its bubble.
 *
 * Options are numbered; a checklist question shows a box per option and
 * takes every answer that applies. One question: picking an option (or
 * sending a typed answer) answers it, and a checklist is confirmed with
 * Send. Several: one question shows at a time; picking an answer to a
 * one-answer question moves on, `< 1/3 >` goes back and forth, and Send on
 * the last one delivers every answer together. Answering one question never
 * locks the others. The card locks once the set is answered, or once the
 * user writes in the chat input instead (the set is then closed). Progress
 * is kept per message, so it survives leaving the chat; a locked card shows
 * the recorded answers and stays on the question last shown.
 */
export function QuestionCard({ messageId, questions, response, onSend }: QuestionCardProps) {
  const { t } = useTranslation('chat')
  const [progress, setProgress] = usePersistedState(UI_STATE.chat.questionProgress(messageId))
  // One-shot guard between the click that sends and the store update that
  // locks the card.
  const sentRef = useRef(false)

  const count = questions.length
  const several = count > 1
  const locked = !!response
  const step = Math.min(Math.max(progress.step, 0), count - 1)
  const question = questions[step]
  const checklist = !!question.multiSelect
  const answers: QuestionAnswer[] = questions.map((_, i) => {
    const answer = locked ? response.answers[i] : progress.answers[i]
    return Array.isArray(answer) && answer.length ? answer : null
  })
  const picked = answers[step] ?? []
  const typed = picked.find(item => !question.options.includes(item))
  const draft = progress.drafts[step] ?? ''
  const last = step === count - 1

  const send = (final: QuestionAnswer[]) => {
    if (locked || sentRef.current) return
    sentRef.current = true
    onSend(messageId, final)
  }

  const withAnswer = (value: QuestionAnswer) => {
    const next = answers.slice()
    next[step] = value && value.length ? value : null
    return next
  }

  const goTo = (target: number) => setProgress(prev => ({ ...prev, step: target }))

  const pick = (option: string) => {
    if (locked) return
    if (checklist) {
      // Keep the options in their order, the typed answer last.
      const chosen = question.options.filter(o => (o === option ? !picked.includes(o) : picked.includes(o)))
      setProgress(prev => ({ ...prev, answers: withAnswer(typed ? [...chosen, typed] : chosen) }))
      return
    }
    if (!several) {
      send([[option]])
      return
    }
    setProgress(prev => ({ ...prev, answers: withAnswer([option]), step: last ? step : step + 1 }))
  }

  const type = (text: string) => {
    if (locked) return
    const value = text.trim()
    setProgress(prev => {
      const drafts = prev.drafts.slice()
      drafts[step] = text
      // On a checklist the typed answer is one more pick; in a set, it is
      // this question's answer while it is there.
      if (checklist) {
        const chosen = picked.filter(item => question.options.includes(item))
        return { ...prev, drafts, answers: withAnswer(value ? [...chosen, value] : chosen) }
      }
      return several ? { ...prev, drafts, answers: withAnswer(value ? [value] : null) } : { ...prev, drafts }
    })
  }

  const submitTyped = () => {
    const value = draft.trim()
    if (!value || locked) return
    if (checklist) {
      if (last) send(answers)
      else goTo(step + 1)
    } else if (!several) send([[value]])
    else if (last) send(withAnswer([value]))
    else setProgress(prev => ({ ...prev, answers: withAnswer([value]), step: step + 1 }))
  }

  const skip = () => {
    const next = withAnswer(null)
    if (last) {
      send(next)
      return
    }
    setProgress(prev => {
      const drafts = prev.drafts.slice()
      drafts[step] = ''
      return { ...prev, drafts, answers: next, step: step + 1 }
    })
  }

  // Every question of the set is laid out in the same grid cell and only the
  // one on show is visible, so the card always has the height of its tallest
  // question: paging through the set never moves the conversation. Nothing
  // appears or disappears when the card locks either (the typed-answer row
  // stays, the status sits in the heading line, the footer depends only on
  // the set's shape).
  const renderStep = (index: number) => {
    const shown = questions[index]
    const isChecklist = !!shown.multiSelect
    const current = index === step
    const stepPicked = answers[index] ?? []
    const stepTyped = stepPicked.find(item => !shown.options.includes(item))
    const stepDraft = progress.drafts[index] ?? ''
    const status = !locked
      ? ''
      : response.closed
        ? t('question.notAnswered')
        : answers[index] === null
          ? t('question.skipped')
          : ''
    // A number for a one-answer question, a box for a checklist.
    const marker = (number: number, on: boolean) => isChecklist
      ? <span className={`${styles.marker} ${styles.box}`} aria-hidden="true">{on && <Check size={12} strokeWidth={3} />}</span>
      : <span className={styles.marker} aria-hidden="true">{number + 1}</span>
    const typedOn = !!stepTyped && (locked || stepTyped === stepDraft.trim())

    return (
      <div key={index} className={`${styles.step} ${current ? styles.current : ''}`} aria-hidden={!current}>
        <div className={styles.heading}>
          <div className={styles.headingLine}>
            <p className={styles.question}>{shown.question}</p>
            {status && <span className={styles.status}>{status}</span>}
          </div>
          {isChecklist && <p className={styles.caption}>{t('question.selectAll')}</p>}
        </div>
        <div className={styles.options}>
          {shown.options.map((option, number) => {
            const on = stepPicked.includes(option)
            return (
              <button
                key={option}
                type="button"
                className={`${styles.option} ${on ? styles.selected : ''}`}
                {...(isChecklist ? { role: 'checkbox', 'aria-checked': on } : { 'aria-pressed': on })}
                disabled={locked}
                tabIndex={current ? undefined : -1}
                onClick={() => current && pick(option)}
              >
                {marker(number, on)}
                <span className={styles.label}>{option}</span>
              </button>
            )
          })}
          {shown.allowFreeText && (locked ? (
            <div className={`${styles.option} ${styles.freeText} ${typedOn ? styles.selected : ''}`} aria-disabled="true">
              {marker(shown.options.length, typedOn)}
              <span className={`${styles.label} ${stepTyped ? '' : styles.placeholder}`}>
                {stepTyped ?? t('question.somethingElse')}
              </span>
            </div>
          ) : (
            <label className={`${styles.option} ${styles.freeText} ${typedOn ? styles.selected : ''}`}>
              {marker(shown.options.length, typedOn)}
              <input
                className={styles.freeTextInput}
                placeholder={t('question.somethingElse')}
                aria-label={t('question.somethingElse')}
                value={stepDraft}
                tabIndex={current ? undefined : -1}
                onChange={event => current && type(event.target.value)}
                onKeyDown={event => {
                  if (current && event.key === 'Enter' && !event.nativeEvent.isComposing) {
                    event.preventDefault()
                    submitTyped()
                  }
                }}
              />
              {/* A one-answer question alone: the typed answer sends from here. */}
              {!several && !isChecklist && stepDraft.trim() && (
                <button
                  type="button"
                  className={styles.freeTextSend}
                  onClick={event => { event.preventDefault(); submitTyped() }}
                  title={t('question.sendAnswer')}
                  aria-label={t('question.sendAnswer')}
                >
                  <ArrowUp size={14} />
                </button>
              )}
            </label>
          ))}
        </div>
      </div>
    )
  }

  // The footer exists for a set (the pager) and for a checklist (its Send),
  // locked or not, so locking never changes the card's height.
  const footer = several || questions.some(q => q.multiSelect)

  return (
    <div
      className={`${styles.card} ${locked ? styles.locked : ''}`}
      role="group"
      aria-label={t('question.aria')}
      onClickCapture={event => {
        // Only the first click of a pointer sequence may act: a double click
        // must not also answer the question that the first click revealed.
        // Keyboard clicks have detail === 0.
        if (event.detail > 1) event.stopPropagation()
      }}
    >
      <div className={styles.steps}>
        {questions.map((_, index) => renderStep(index))}
      </div>
      {footer && (
        <div className={styles.footer}>
          {several ? (
            <div className={styles.pager}>
              <button
                type="button"
                className={styles.pageButton}
                onClick={() => goTo(step - 1)}
                disabled={step === 0}
                aria-label={t('question.previous')}
                title={t('question.previous')}
              >
                <ChevronLeft size={14} />
              </button>
              <span className={styles.position} aria-label={t('question.step', { index: step + 1, total: count })}>
                {step + 1}/{count}
              </span>
              <button
                type="button"
                className={styles.pageButton}
                onClick={() => goTo(step + 1)}
                disabled={last}
                aria-label={t('question.nextQuestion')}
                title={t('question.nextQuestion')}
              >
                <ChevronRight size={14} />
              </button>
            </div>
          ) : <span />}
          {!locked && (
            <div className={styles.actions}>
              {several && <Button variant="ghost" size="sm" onClick={skip}>{t('question.skip')}</Button>}
              {last ? (
                <Button size="sm" onClick={() => send(answers)} disabled={answers[step] === null}>{t('question.send')}</Button>
              ) : (
                <Button size="sm" onClick={() => goTo(step + 1)} disabled={answers[step] === null}>
                  {t('question.next')}
                </Button>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  )
}
