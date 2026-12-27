import { GitFork } from 'lucide-react'
import { useNavigate } from 'react-router-dom'
import type { SessionInfo } from '../../types'
import styles from './Chat.module.css'

/** The line in a fork under the messages it copied. It opens the chat they
 *  came from, unless that chat was deleted. */
export function ForkedFrom({ source, text }: { source: SessionInfo | undefined; text: string }) {
  const navigate = useNavigate()
  const label = <><GitFork size={12} aria-hidden /><span className={styles.forkedFromText}>{text}</span></>
  return (
    <div className={styles.dateDivider}>
      <span className={styles.dateDividerLine} />
      {source ? (
        <button
          type="button"
          className={`${styles.dateDividerLabel} ${styles.forkedFrom}`}
          onClick={() => navigate(source.type === 'main' ? '/' : `/session/${source.id}`)}
        >
          {label}
        </button>
      ) : (
        <span className={`${styles.dateDividerLabel} ${styles.forkedFrom}`}>{label}</span>
      )}
      <span className={styles.dateDividerLine} />
    </div>
  )
}
