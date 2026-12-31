import { useEffect, useRef } from 'react'
import { useTranslation } from 'react-i18next'
import type { ChartPart } from '../../types'
import { useTheme } from '../../contexts/ThemeContext'
import styles from './ChatCard.module.css'

/** One series, so one colour and no legend. Pointing at a column shows its value. */
export function CardChart({ part }: { part: ChartPart }) {
  const { i18n } = useTranslation('chat')
  const { theme } = useTheme()
  const canvas = useRef<HTMLCanvasElement>(null)

  const language = part.prefix === '₹' ? 'en-IN' : i18n.language
  const format = (value: number, options?: Intl.NumberFormatOptions) => {
    const size = Math.abs(value)
    const digits = options ?? (size && size < 1 ? { maximumSignificantDigits: 3 } : { maximumFractionDigits: 2 })
    return `${value < 0 ? '−' : ''}${part.prefix}${new Intl.NumberFormat(language, digits).format(size)}${part.suffix}`
  }

  useEffect(() => {
    let chart: { destroy(): void } | undefined
    let gone = false
    // Loaded with the first chart, not with the app.
    void import('chart.js/auto').then(({ default: Chart }) => {
      if (gone || !canvas.current) return
      const css = getComputedStyle(canvas.current)
      const color = (name: string) => css.getPropertyValue(name).trim()
      const font = { family: css.fontFamily }
      const ticks = { color: color('--text-secondary'), font }
      const long = part.values.some(value => Math.abs(value) >= 100_000)
      chart = new Chart(canvas.current, {
        type: part.kind,
        data: {
          labels: part.labels,
          datasets: [{
            data: part.values,
            backgroundColor: color(part.kind === 'line' ? '--color-info-subtle' : '--color-info'),
            borderColor: color('--color-info'),
            pointBackgroundColor: color('--color-info'),
            borderWidth: part.kind === 'line' ? 2 : 0,
            borderRadius: 4,
            maxBarThickness: 48,
            fill: 'origin',
          }],
        },
        options: {
          animation: false,
          maintainAspectRatio: false,
          interaction: { mode: 'index', intersect: false },
          plugins: {
            legend: { display: false },
            tooltip: { displayColors: false, titleFont: font, bodyFont: font, callbacks: { label: item => format(item.parsed.y ?? 0) } },
          },
          scales: {
            x: { grid: { display: false }, ticks },
            y: {
              beginAtZero: true,
              grid: { color: color('--border-primary') },
              ticks: {
                ...ticks,
                maxTicksLimit: 6,
                callback: value => format(Number(value), long ? { notation: 'compact', maximumFractionDigits: 2 } : undefined),
              },
            },
          },
        },
      })
    })
    return () => { gone = true; chart?.destroy() }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- format follows from these
  }, [part, language, theme])

  return (
    <div className={styles.chart}>
      <canvas ref={canvas} role="img" aria-label={part.labels.map((label, i) => `${label}: ${format(part.values[i])}`).join(', ')} />
    </div>
  )
}
