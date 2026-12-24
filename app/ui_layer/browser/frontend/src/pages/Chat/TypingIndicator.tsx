import { useTranslation } from 'react-i18next'
import { WorkingLabel } from '../../components/activity/ActivityBlocks'
import { RunMascot } from '../../features/mascot'
import styles from '../../components/activity/ActivityBlocks.module.css'

// In-timeline "Working…" row rendered as the LAST row of the session
// timeline while the agent is busy but no action row is currently
// running (running actions already show their own spinner). Reuses the
// action-row layout; the mascot stands beside it.
// ``status``: what the current step is doing, shown in place of "Working".
export function TypingIndicatorRow({ status }: { status?: string }) {
  const { t } = useTranslation(['chat', 'common'])
  return (
    <div className={styles.actionRow} role="status" aria-label={t('chat:working.aria')}>
      <RunMascot />
      <WorkingLabel status={status} fallback={t('chat:working.label')} />
    </div>
  )
}
