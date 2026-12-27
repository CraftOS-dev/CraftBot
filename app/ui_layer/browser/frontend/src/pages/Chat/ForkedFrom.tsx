import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import { forkSourceTitle, type Translate } from '../../components/Chat/timeline'
import { formatTime } from '../../i18n/format'
import type { ChatMessage, SessionInfo } from '../../types'
import styles from './ChatPage.module.css'

/** The system message in a fork, under the messages it copied. The name of the
 *  chat they came from opens it, unless that chat was deleted. */
export function ForkedFrom({ message, source }: { message: ChatMessage; source: SessionInfo | undefined }) {
  const { t } = useTranslation(['chat', 'nav'])
  const title = source ? forkSourceTitle(source, t as unknown as Translate) : ''
  const at = title ? message.content.indexOf(title) : -1
  return (
    <div className={`${styles.messageWrapper} ${styles.systemWrapper}`}>
      <div className={`${styles.message} ${styles.system}`}>
        <div className={styles.messageHeader}>
          <span className={styles.sender}>{message.sender}</span>
          <span className={styles.timestamp}>
            {formatTime(new Date(message.timestamp * 1000), { hour: 'numeric', minute: '2-digit' })}
          </span>
        </div>
        <div className={styles.messageContent}>
          {source && at !== -1 ? (
            <>
              {message.content.slice(0, at)}
              <Link className={styles.forkSource} to={source.type === 'main' ? '/' : `/session/${source.id}`}>{title}</Link>
              {message.content.slice(at + title.length)}
            </>
          ) : message.content}
        </div>
      </div>
    </div>
  )
}
