import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { ChartPart } from '../../types'
import styles from './ChatCard.module.css'

const HEIGHT = 220
/** Px a character of the 12px chart text takes. */
const CHAR = 7

/** Round axis steps (1, 2, 2.5 or 5 times a power of ten) that hold the data. */
function axisTicks(values: number[]): number[] {
  const high = Math.max(0, ...values), low = Math.min(0, ...values)
  const rough = (high - low || 1) / 4
  const power = 10 ** Math.floor(Math.log10(rough))
  const step = [1, 2, 2.5, 5, 10].map(n => n * power).find(n => n >= rough * 0.999) ?? rough
  const first = Math.floor(low / step + 1e-9)
  // At least one step, so that a chart of zeros has a scale too.
  const last = Math.max(first + 1, Math.ceil(high / step - 1e-9))
  return Array.from({ length: last - first + 1 }, (_, i) => (first + i) * step)
}

/** One series, so one colour. It is drawn at the width it has, so its text
 *  stays readable in a narrow chat. Values stand on the columns while they
 *  fit; pointing at a column, or the arrow keys, shows any of them. */
export function CardChart({ part }: { part: ChartPart }) {
  const { i18n } = useTranslation('chat')
  const box = useRef<HTMLDivElement>(null)
  const [width, setWidth] = useState(480)
  const [active, setActive] = useState<number | null>(null)
  useEffect(() => {
    if (!box.current) return
    const observer = new ResizeObserver(([entry]) => setWidth(Math.max(120, entry.contentRect.width)))
    observer.observe(box.current)
    return () => observer.disconnect()
  }, [])

  const { labels, values, kind } = part
  const count = values.length
  const language = part.prefix === '₹' ? 'en-IN' : i18n.language
  const format = (value: number, options?: Intl.NumberFormatOptions) => {
    const size = Math.abs(value)
    const digits = options ?? (size && size < 1 ? { maximumSignificantDigits: 3 } : { maximumFractionDigits: 2 })
    return `${value < 0 ? '−' : ''}${part.prefix}${new Intl.NumberFormat(language, digits).format(size)}${part.suffix}`
  }
  const ticks = axisTicks(values)
  const long = ticks.some(tick => Math.abs(tick) >= 100_000)
  const tickText = (tick: number) => format(tick, long ? { notation: 'compact', maximumFractionDigits: 2 } : undefined)

  const left = 12 + Math.max(...ticks.map(tick => tickText(tick).length)) * CHAR
  const top = 22, bottom = 26
  const high = ticks[ticks.length - 1], low = ticks[0]
  const y = (value: number) => top + (high - value) / (high - low) * (HEIGHT - top - bottom)
  const step = (width - left) / count
  const x = (index: number) => left + step * (index + 0.5)
  const bar = Math.min(48, step * 0.62)
  // Labels that would run into each other are left out in turn.
  const every = Math.max(1, Math.ceil((Math.min(8, Math.max(...labels.map(l => l.length))) * CHAR + 8) / step))
  const room = Math.floor(step * every / CHAR) - 1
  const cut = (label: string) => label.length > room ? `${label.slice(0, Math.max(1, room - 1))}…` : label
  const best = values.indexOf(Math.max(...values))
  const fits = count <= 6 && Math.max(...values.map(v => format(v).length)) * CHAR < step
  // Every bar carries its value; a line says where it starts, peaks and ends.
  const labelled = (i: number) => i === best || (fits && (kind === 'bar' || i === 0 || i === count - 1))
  // A low point's value goes under it, where the line does not pass.
  const under = (i: number) => kind === 'line'
    ? (values[i - 1] ?? Infinity) > values[i] && (values[i + 1] ?? Infinity) > values[i] && y(values[i]) + 20 < y(low)
    : values[i] < 0
  // A value at the end of a line stays inside the chart.
  const inside = (i: number) => {
    const half = format(values[i]).length * CHAR / 2
    return Math.min(width - half, Math.max(left + half, x(i)))
  }
  const points = values.map((value, i) => `${x(i)},${y(value)}`)
  const move = (by: number) => setActive(now => now === null ? 0 : Math.min(count - 1, Math.max(0, now + by)))

  return (
    <div className={styles.chartBox} ref={box}>
      <svg
        className={styles.chart}
        width={width}
        height={HEIGHT}
        role="img"
        aria-label={labels.map((label, i) => `${label}: ${format(values[i])}`).join(', ')}
        tabIndex={0}
        onMouseLeave={() => setActive(null)}
        onBlur={() => setActive(null)}
        onKeyDown={event => {
          if (event.key === 'ArrowRight' || event.key === 'ArrowLeft') {
            event.preventDefault()
            move(event.key === 'ArrowRight' ? 1 : -1)
          }
          if (event.key === 'Escape') setActive(null)
        }}
      >
        {ticks.map(tick => (
          <g key={tick}>
            <line x1={left} x2={width} y1={y(tick)} y2={y(tick)} className={tick === 0 ? styles.axis : styles.grid} />
            <text x={left - 8} y={y(tick) + 4} textAnchor="end" className={styles.axisLabel}>{tickText(tick)}</text>
          </g>
        ))}
        {active !== null && (
          <rect x={left + step * active} y={top} width={step} height={HEIGHT - top - bottom} className={styles.activeColumn} />
        )}
        {kind === 'line' && <>
          <polygon points={`${x(0)},${y(0)} ${points.join(' ')} ${x(count - 1)},${y(0)}`} className={styles.area} />
          <polyline points={points.join(' ')} className={styles.line} />
        </>}
        {values.map((value, i) => (
          <g key={i}>
            {kind === 'bar'
              ? <rect x={x(i) - bar / 2} y={Math.min(y(value), y(0))} width={bar} height={Math.abs(y(value) - y(0))} rx={Math.min(4, Math.abs(y(value) - y(0)) / 2)} className={styles.mark} />
              : <circle cx={x(i)} cy={y(value)} r={active === i ? 6 : 4} className={styles.dot} />}
            {labelled(i) && active === null && (
              <text x={inside(i)} y={under(i) ? y(value) + 18 : y(value) - 9} textAnchor="middle" className={styles.valueLabel}>{format(value)}</text>
            )}
            {i % every === 0 && (
              <text x={x(i)} y={HEIGHT - 6} textAnchor="middle" className={styles.axisLabel}>{cut(labels[i])}</text>
            )}
            <rect x={left + step * i} y="0" width={step} height={HEIGHT} fill="transparent" onMouseEnter={() => setActive(i)} />
          </g>
        ))}
      </svg>
      {active !== null && (
        <div className={styles.tip} role="status" style={{ left: Math.min(width - 60, Math.max(60, x(active))) }}>
          <span className={styles.tipLabel}>{labels[active]}</span>
          <span className={styles.tipValue}>{format(values[active])}</span>
        </div>
      )}
    </div>
  )
}
