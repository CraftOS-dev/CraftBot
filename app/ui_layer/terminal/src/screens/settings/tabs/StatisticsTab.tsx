/**
 * Settings > Data & Statistics, as the browser's tab: the time range, LLM
 * requests by hour of the day, token usage (input, output and cached, each
 * with its share of the total) and how long CraftBot has been running. The
 * figures are polled while the tab is open. Strings are the browser's own
 * (settings:statistics.*).
 */
import { useTranslation } from 'react-i18next'
import { useAppDispatch, useAppSelector } from '../../../state/hooks'
import { RESOURCES, useResource } from '../../../../../browser/frontend/src/store/resources'
import { selectUsageStats } from '../../../../../browser/frontend/src/store/selectors/usageStats'
import { selectUiState } from '../../../../../browser/frontend/src/store/selectors/ui'
import { setUiState } from '../../../../../browser/frontend/src/store/slices/uiSlice'
import { UI_STATE } from '../../../../../browser/frontend/src/store/uiState'
import type { UsagePeriod } from '../../../../../browser/frontend/src/types'
import { bars, compactNumber, meter } from '../../../ui/charts'
import { width as cells } from '../../../text/width'
import { useTab, useTabKeys } from '../tabContext'
import { FormView, useForm, type FormRow, type Tone } from '../coreForm'
import { hourAxis, uptimeParts } from '../coreLogic'

const PERIODS: UsagePeriod[] = ['1h', '1d', '1w', '1m', 'total']
const PERIOD_STATE = UI_STATE.settings.statisticsPeriod
const CHART_ROWS = 4
/** A note row's indent, plus the cell its text never fills. */
const NOTE_MARGIN = 3

export function StatisticsTab() {
  const { t, i18n } = useTranslation('settings')
  const { active, width, height } = useTab()
  const form = useForm()
  const dispatch = useAppDispatch()
  useResource(RESOURCES.usageStats)
  const stats = useAppSelector(selectUsageStats)
  const period = useAppSelector(s => selectUiState(s, PERIOD_STATE))

  const number = (value: number) => new Intl.NumberFormat(i18n.language).format(value)
  const percent = (ratio: number) => new Intl.NumberFormat(i18n.language, { style: 'percent' }).format(ratio)
  const hour = (h: number) => new Intl.DateTimeFormat(i18n.language, { hour: 'numeric' }).format(new Date(2000, 0, 1, h))

  const rows: FormRow[] = [
    {
      kind: 'choice',
      id: 'period',
      label: t('statistics.period'),
      value: period,
      options: PERIODS.map(p => ({ value: p, label: t(`statistics.periods.${p}`) })),
      onChange: value => dispatch(setUiState(PERIOD_STATE, value as UsagePeriod)),
    },
  ]

  if (!stats) {
    rows.push({ kind: 'note', text: t('statistics.loading') })
  } else {
    const current = stats.periods[period]

    // Usage patterns: requests per hour of the day, the scale on the right.
    const hourly = current.hourly.length === 24 ? current.hourly : new Array<number>(24).fill(0)
    const peak = Math.max(...hourly)
    const top = ` ${compactNumber(peak)}`
    const chartWidth = Math.max(24, Math.floor((width - NOTE_MARGIN - cells(top)) / 24) * 24)
    const chart = bars(hourly, chartWidth, CHART_ROWS)
    rows.push(
      { kind: 'heading', text: t('statistics.usage.title') },
      ...chart.map((line, i): FormRow => ({
        kind: 'note',
        text: line + (i === 0 ? top : i === chart.length - 1 ? ' 0' : ''),
        tone: 'brand',
        maxLines: 1,
      })),
      { kind: 'note', text: hourAxis(chartWidth, 24, hour), maxLines: 1 },
      { kind: 'info', label: t('statistics.usage.requests'), value: number(current.requests) },
      {
        kind: 'info',
        label: t('statistics.usage.peakHour'),
        value: peak > 0 ? hour(hourly.indexOf(peak)) : t('statistics.usage.none'),
      },
      { kind: 'info', label: t('statistics.usage.peakCount'), value: number(peak) },
    )

    // Token usage: each kind's share of the three together, then its count.
    const tokens: { kind: 'input' | 'output' | 'cached'; value: number; tone: Tone }[] = [
      { kind: 'input', value: current.inputTokens, tone: 'brand' },
      { kind: 'output', value: current.outputTokens, tone: 'info' },
      { kind: 'cached', value: current.cachedTokens, tone: 'success' },
    ]
    const sum = tokens.reduce((total, token) => total + token.value, 0)
    const barWidth = Math.max(4, Math.min(20, Math.floor(width / 3)))
    rows.push(
      { kind: 'heading', text: t('statistics.tokens.title') },
      ...tokens.map((token): FormRow => {
        const share = sum > 0 ? token.value / sum : 0
        return {
          kind: 'info',
          label: t(`statistics.tokens.${token.kind}`),
          value: `${meter(share, barWidth)} ${percent(share)}`,
          tone: token.tone,
          detail: compactNumber(token.value),
        }
      }),
    )

    const parts = uptimeParts(stats.uptimeSeconds)
    const uptime = parts.days > 0
      ? t('statistics.uptime.dhm', { ...parts })
      : parts.hours > 0
        ? t('statistics.uptime.hm', { ...parts })
        : t('statistics.uptime.m', { ...parts })
    rows.push(
      { kind: 'heading', text: t('statistics.uptime.title') },
      { kind: 'info', label: t('statistics.uptime.sinceStart'), value: uptime },
    )
  }

  useTabKeys((input, key) => form.handleKey(rows, input, key))

  return <FormView form={form} rows={rows} width={width} height={height} active={active} />
}
