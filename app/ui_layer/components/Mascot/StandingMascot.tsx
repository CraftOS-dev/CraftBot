import { CraftBotMascot } from './CraftBotMascot'
import { useMascot } from './useMascot'
import styles from './Mascot.module.css'

interface Props {
  /** Pixel size of the mascot SVG. */
  size: number
}

/** A live mascot whose body keeps its place: it breathes, blinks, looks at the
 *  cursor now and then, sleeps, and its face reacts. */
export function StandingMascot({ size }: Props) {
  const { wanderRef, handleClick, mascotProps, name } = useMascot({ maxAmplitude: 0, still: true })
  return (
    <span ref={wanderRef} className={styles.standing} onClick={handleClick} title={name} data-mascot={mascotProps.state}>
      <CraftBotMascot size={size} {...mascotProps} />
    </span>
  )
}
