import { useTranslation } from 'react-i18next'
import { ACCENT_COLORS, BODY_COLORS, type MascotColors } from '@mascot'
import { useAppSelector } from '../../store/hooks'
import { selectConnected } from '../../store/selectors/connection'
import { useMascotColors } from './useMascotColors'
import styles from './Mascot.module.css'

const PARTS = { body: BODY_COLORS, accent: ACCENT_COLORS }
const NAMES: Record<string, string> = {
  '#FFFEFE': 'white', '#FFFFFF': 'white', '#FFE7C2': 'cream', '#FFC9BC': 'peach', '#D9C7FF': 'lilac', '#BFE0FF': 'sky', '#BFEFCB': 'mint',
  '#5B5F6B': 'gray', '#1B1C20': 'black', '#FF4F19': 'orange', '#E8A400': 'gold', '#28B86B': 'green', '#2F86FF': 'blue', '#8E57FF': 'purple', '#FF4FA0': 'pink',
}

/** One part of the mascot: its name, the color it has, and the colors to
 *  choose from (any other too). Every mascot on screen shows the choice at
 *  once. */
export function MascotColorPicker({ part }: { part: keyof MascotColors }) {
  const { t } = useTranslation('settings')
  const { colors, choose } = useMascotColors()
  const connected = useAppSelector(selectConnected)
  const value = colors[part]
  const own = !PARTS[part].includes(value)
  const label = t(`general.mascot.${part}`)
  const nameOf = (color: string) => t(`general.mascot.colors.${NAMES[color]}` as 'general.mascot.colors.white')
  return <div className={styles.part}>
    <div className={styles.partName}>
      {label}
      <span className={styles.colorName}>{own ? value : nameOf(value)}</span>
    </div>
    <div className={styles.swatches} role="radiogroup" aria-label={label}>
      {PARTS[part].map(color => (
        <button key={color} type="button" role="radio" aria-checked={color === value} aria-label={nameOf(color)} title={nameOf(color)} disabled={!connected}
          className={`${styles.swatch} ${color === value ? styles.swatchOn : ''}`} style={{ background: color }} onClick={() => choose({ [part]: color })} />
      ))}
      <label className={`${styles.swatch} ${styles.anyColor} ${own ? styles.swatchOn : ''}`} title={t('general.mascot.anyColor')}>
        <input type="color" value={value} disabled={!connected} aria-label={`${label}: ${t('general.mascot.anyColor')}`}
          onChange={event => choose({ [part]: event.target.value.toUpperCase() })} />
      </label>
    </div>
  </div>
}
