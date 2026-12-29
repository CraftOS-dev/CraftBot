/**
 * The comments on passages that go with the next message, above the
 * composer: how many, and the newest. Backspace in an empty composer takes
 * the newest back. They are written in the transcript (key c).
 */
import { Text } from 'ink'
import { useTranslation } from 'react-i18next'
import type { ChatComment } from '../../../browser/frontend/src/store/uiState'
import { stripEmoji } from '../text/emoji'
import { oneLine, truncate } from '../text/width'
import { glyphs, ink } from '../theme/theme'

export function CommentsLine({ comments, columns }: { comments: ChatComment[]; columns: number }) {
  const { t } = useTranslation('tui')
  if (comments.length === 0) return null
  const g = glyphs()
  const newest = oneLine(stripEmoji(comments[comments.length - 1].comment))
  return (
    <Text>
      <Text color={ink.border}>{`  ${g.vbar} `}</Text>
      <Text color={ink.muted}>{truncate(t('composer.comments', { count: comments.length, newest }), columns - 5)}</Text>
    </Text>
  )
}
