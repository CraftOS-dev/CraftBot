/**
 * The pinned box above the composer for anything that waits on the user: an
 * agent's set of questions, or a choice such as Continue / Stop at a limit.
 * It holds the agent's message and the question on show; the transcript
 * records them, with the answers, once the set is answered or closed. A set's
 * questions show one at a time, in order ("2 of 3"); their answers are sent
 * together after the last one. Typing a normal message closes the questions
 * instead; Tab moves focus into the box to pick an option with digits or
 * arrows and Enter (Space ticks the options of a checklist question, s skips
 * a question of a set). Esc gives focus back, so a question never swallows
 * typing.
 *
 *   ╭─ Aria is asking · 1 of 2 ─────────────────────────╮
 *   │ I found two free slots tonight.                    │
 *   │ Which time works for you?                          │
 *   │ ❯ 1. 19:00                                         │
 *   │   2. 20:00                                         │
 *   ╰─ Tab to answer · A typed message closes them ──────╯
 *
 * The title rides the top edge and the hint the bottom edge. The pointer and
 * the selection chip show only while the box has focus.
 */
import { Box, Text } from 'ink'
import { useTranslation } from 'react-i18next'
import type { ChatMessage } from '../../../browser/frontend/src/types'
import { borderStyle, chip, glyphs, ink } from '../theme/theme'
import { padEnd, truncate, wrap, wrapLines } from '../text/width'
import { renderMarkdown } from '../render/markdown'
import { stripEmoji } from '../text/emoji'
import { TitledBorder } from '../ui/TitledBorder'
import { choiceOptions } from './sessionLive'

const MAX_BODY_LINES = 8

function bodyLines(message: ChatMessage, inner: number, max: number): string[] {
  if (!message.content?.trim()) return []
  const lines = wrapLines(renderMarkdown(message.content, inner), inner)
  if (lines.length <= max) return lines
  return [...lines.slice(0, max - 1), `${lines[max - 1]} ${glyphs().ellipsis}`]
}

function questionLines(message: ChatMessage, step: number, inner: number): string[] {
  const question = message.questions?.[step]
  return question ? wrap(stripEmoji(question.question), inner) : []
}

/** Rows for a question and its options: those of the set's tallest
 *  question, so moving to the next question never changes the box's
 *  height (the live region and composer stay put). */
function questionRows(message: ChatMessage, inner: number): number {
  const steps = message.questions?.length ? message.questions.map((_, i) => i) : [0]
  return Math.max(...steps.map(i => questionLines(message, i, inner).length + choiceOptions(message, i).length))
}

export interface ChoiceBoxProps {
  message: ChatMessage
  /** The question of the set on show (its answered ones come before it). */
  step: number
  /** The options ticked, when that question is a checklist. */
  ticked?: number[]
  focused: boolean
  selected: number
  columns: number
  /** Most rows the message's text takes (the rest is cut with an ellipsis). */
  maxBodyLines?: number
}

export function ChoiceBox({ message, step, ticked = [], focused, selected, columns, maxBodyLines = MAX_BODY_LINES }: ChoiceBoxProps) {
  const { t } = useTranslation('tui')
  const g = glyphs()
  const asking = !!message.questions?.length
  const total = message.questions?.length ?? 0
  const checklist = !!message.questions?.[step]?.multiSelect
  const options = choiceOptions(message, step)
  const inner = Math.max(10, columns - 4)
  const shownQuestion = questionLines(message, step, inner)
  const spare = questionRows(message, inner) - shownQuestion.length - options.length
  const name = stripEmoji(message.sender)
  const title = !asking
    ? t('question.choiceTitle')
    : total > 1
      ? t('question.titleStep', { name, index: step + 1, total })
      : t('question.title', { name })
  const hint = focused
    ? asking
      ? t(checklist
        ? total > 1 ? 'question.focusedCheckStepHint' : 'question.focusedCheckHint'
        : total > 1 ? 'question.focusedStepHint' : 'question.focusedHint')
      : t('question.focusedChoiceHint')
    : asking
      ? t('question.hint')
      : t('question.choiceHint')
  const edge = focused ? ink.focus : ink.brand

  return (
    <Box flexDirection="column" width={columns}>
      <TitledBorder title={title} columns={columns} color={edge} titleColor={ink.brand} />
      <Box flexDirection="column" borderStyle={borderStyle()} borderTop={false} borderBottom={false} borderColor={edge} paddingX={1} width={columns}>
        {bodyLines(message, inner, maxBodyLines).map((line, i) => (
          <Text key={`body-${i}`} bold={!asking}>{line}</Text>
        ))}
        {shownQuestion.map((line, i) => (
          <Text key={`question-${i}`} bold>{line}</Text>
        ))}
        {options.map((option, i) => {
          const active = focused && i === selected
          // A checklist question shows a box per option.
          const box = checklist ? `${ticked.includes(i) ? '[x]' : '[ ]'} ` : ''
          const label = truncate(`${box}${i + 1}. ${stripEmoji(option)}`, Math.max(8, inner - 2))
          // The chip spans the row; padding keeps its right edge straight.
          const rest = active && chip.bg ? padEnd(label, inner - 2).slice(label.length) : ''
          return (
            <Text key={option}>
              <Text color={ink.focus} bold>{active ? `${g.pointer} ` : '  '}</Text>
              <Text color={active ? chip.fg : undefined} backgroundColor={active ? chip.bg : undefined} bold={active}>{label}</Text>
              <Text backgroundColor={active ? chip.bg : undefined}>{rest}</Text>
            </Text>
          )
        })}
        {Array.from({ length: Math.max(0, spare) }, (_, i) => (
          <Text key={`spare-${i}`}> </Text>
        ))}
      </Box>
      <TitledBorder title={hint} columns={columns} edge="bottom" color={edge} titleColor={ink.muted} titleBold={false} />
    </Box>
  )
}

/** Rows the box takes, for the live region's height budget. */
export function choiceBoxHeight(message: ChatMessage, columns: number, maxBodyLines = MAX_BODY_LINES): number {
  const inner = Math.max(10, columns - 4)
  // Top edge, the message, the tallest question with its options, bottom edge.
  return 1 + bodyLines(message, inner, maxBodyLines).length + questionRows(message, inner) + 1
}
