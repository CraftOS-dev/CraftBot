import { Loader2 } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { usePersistedState } from '../../hooks'
import { formatNumber, formatTime } from '../../i18n/format'
import { useAppSelector } from '../../store/hooks'
import { RESOURCES, useResource } from '../../store/resources'
import { selectUsageStats } from '../../store/selectors/usageStats'
import { UI_STATE } from '../../store/uiState'
import type { UsagePeriod } from '../../types'
import styles from './SettingsPage.module.css'
import statsStyles from './StatisticsSettings.module.css'
import {
  SettingsPanel,
  SettingsSection,
  SettingsRow,
  SettingsBlock,
  SettingsEmpty,
  SettingsSelect,
} from './SettingsLayout'

const PERIODS: UsagePeriod[] = ['1h', '1d', '1w', '1m', 'total']
const AXIS_HOURS = [0, 6, 12, 18]

/** Exact below a million, then short: 1,532,532 reads "1.5M". */
function formatTokens(value: number): string {
  return value >= 1_000_000
    ? formatNumber(value, { notation: 'compact', maximumFractionDigits: 1 })
    : formatNumber(value)
}

/** The hour of the day in the user's clock ("3 PM", "15時"). */
function formatHour(hour: number): string {
  return formatTime(new Date(2000, 0, 1, hour), { hour: 'numeric' })
}

export function StatisticsSettings() {
  const { t } = useTranslation(['settings'])
  const [period, setPeriod] = usePersistedState(UI_STATE.settings.statisticsPeriod)
  const stats = useAppSelector(selectUsageStats)
  useResource(RESOURCES.usageStats)

  const periodSelect = (
    <SettingsSelect
      value={period}
      onChange={e => setPeriod(e.target.value as UsagePeriod)}
      aria-label={t('settings:statistics.period')}
    >
      {PERIODS.map(p => (
        <option key={p} value={p}>{t(`settings:statistics.periods.${p}`)}</option>
      ))}
    </SettingsSelect>
  )

  if (!stats) {
    return (
      <SettingsPanel title={t('settings:nav.statistics')} actions={periodSelect}>
        <SettingsSection>
          <SettingsEmpty>
            <span className={statsStyles.loading}>
              <Loader2 size={14} className={styles.spinning} />
              {t('settings:statistics.loading')}
            </span>
          </SettingsEmpty>
        </SettingsSection>
      </SettingsPanel>
    )
  }

  const current = stats.periods[period]

  // Usage patterns: requests per hour of the day.
  const hourly = current.hourly.length === 24 ? current.hourly : new Array<number>(24).fill(0)
  const peak = Math.max(...hourly)
  const peakHour = hourly.indexOf(peak)
  // The last hour and the last 24 hours mark the hour we are in.
  const nowHour = period === '1h' || period === '1d' ? new Date().getHours() : -1

  // Token usage: the three kinds of tokens are shares of their sum.
  const tokens = [
    { kind: 'input', value: current.inputTokens, color: statsStyles.input },
    { kind: 'output', value: current.outputTokens, color: statsStyles.output },
    { kind: 'cached', value: current.cachedTokens, color: statsStyles.cached },
  ] as const
  const tokenSum = tokens.reduce((sum, token) => sum + token.value, 0)
  const share = (value: number) => (tokenSum > 0 ? value / tokenSum : 0)

  const seconds = Math.max(0, stats.uptimeSeconds)
  const days = Math.floor(seconds / 86400)
  const hours = Math.floor((seconds % 86400) / 3600)
  const minutes = Math.floor((seconds % 3600) / 60)
  const uptime = days > 0
    ? t('settings:statistics.uptime.dhm', { days, hours, minutes })
    : hours > 0
      ? t('settings:statistics.uptime.hm', { hours, minutes })
      : t('settings:statistics.uptime.m', { minutes })

  return (
    <SettingsPanel title={t('settings:nav.statistics')} actions={periodSelect}>
      <SettingsSection title={t('settings:statistics.usage.title')} tip={t('settings:statistics.usage.tip')}>
        <SettingsBlock>
          <div className={statsStyles.hourly}>
            <div className={statsStyles.chart}>
              {hourly.map((count, hour) => (
                <div
                  key={hour}
                  className={statsStyles.barSlot}
                  title={t('settings:statistics.usage.barTooltip', { time: formatHour(hour), count })}
                >
                  <div
                    className={`${statsStyles.bar} ${hour === nowHour ? statsStyles.barNow : ''}`}
                    style={{ height: `${peak > 0 ? (count / peak) * 100 : 0}%` }}
                  />
                </div>
              ))}
            </div>
            <div className={statsStyles.axis}>
              {AXIS_HOURS.map(hour => <span key={hour}>{formatHour(hour)}</span>)}
            </div>
          </div>
        </SettingsBlock>
        <SettingsRow label={t('settings:statistics.usage.requests')}>
          <span className={statsStyles.value}>{formatNumber(current.requests)}</span>
        </SettingsRow>
        <SettingsRow label={t('settings:statistics.usage.peakHour')}>
          <span className={statsStyles.value}>
            {peak > 0 ? formatHour(peakHour) : t('settings:statistics.usage.none')}
          </span>
        </SettingsRow>
        <SettingsRow label={t('settings:statistics.usage.peakCount')}>
          <span className={statsStyles.value}>{formatNumber(peak)}</span>
        </SettingsRow>
      </SettingsSection>

      <SettingsSection title={t('settings:statistics.tokens.title')} tip={t('settings:statistics.tokens.tip')}>
        <SettingsBlock>
          <div className={statsStyles.shareBar}>
            {tokens.map(token => (
              <div
                key={token.kind}
                className={token.color}
                style={{ width: `${share(token.value) * 100}%` }}
              />
            ))}
          </div>
        </SettingsBlock>
        {tokens.map(token => (
          <SettingsRow
            key={token.kind}
            label={t(`settings:statistics.tokens.${token.kind}`)}
            icon={<span className={`${statsStyles.swatch} ${token.color}`} />}
          >
            <span className={statsStyles.value} title={formatNumber(token.value)}>{formatTokens(token.value)}</span>
            <span className={statsStyles.share}>
              {formatNumber(share(token.value), { style: 'percent' })}
            </span>
          </SettingsRow>
        ))}
      </SettingsSection>

      <SettingsSection title={t('settings:statistics.uptime.title')}>
        <SettingsRow label={t('settings:statistics.uptime.sinceStart')}>
          <span className={statsStyles.value}>{uptime}</span>
        </SettingsRow>
      </SettingsSection>
    </SettingsPanel>
  )
}
