import { useTranslation } from 'react-i18next'
import { RotateCcw } from 'lucide-react'
import { CraftBotMascot, ORIGINAL_COLORS, isOriginal } from '@mascot'
import { Button } from '../../components/ui/Button'
import { MascotColorPicker } from './MascotColorPicker'
import { useMascotColors } from './useMascotColors'
import styles from './Mascot.module.css'

/** Choosing the mascot's colors: a still picture of it beside the colors of
 *  its two parts. */
export function MascotCustomizer() {
  const { t } = useTranslation('settings')
  const { colors, choose } = useMascotColors()
  return <div className={styles.customizer}>
    <div className={styles.preview}><CraftBotMascot state="resting" size={120} animated={false} /></div>
    <div className={styles.parts}>
      <MascotColorPicker part="body" />
      <MascotColorPicker part="accent" />
      <Button variant="ghost" size="sm" className={styles.original} icon={<RotateCcw size={13} />} disabled={isOriginal(colors)} onClick={() => choose(ORIGINAL_COLORS)}>
        {t('general.mascot.original')}
      </Button>
    </div>
  </div>
}
