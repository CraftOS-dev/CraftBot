import { useRef, useState } from 'react'
import { CraftBotMascot } from './CraftBotMascot'
import { useMascot } from './useMascot'
import { useStageMeasure } from './useStageMeasure'
import { LEAVE_DURATION_MS, computeMaxAmplitude } from './mascotEngine'
import styles from './Mascot.module.css'

// Lightweight mascot for the New Chat hero and the Agent App build view: no
// stage scene, no zoom, no narration. Same character and same behavior as
// every live mascot (useMascot), wandering across the strip's width.
interface Props {
  /** Pixel size of the mascot SVG. */
  size?: number
  /** When true, plays the exit dive: crouch, spring up, drop down behind
   *  the input shell (which paints above the mascot). The parent unmounts
   *  the component after DRAFT_MASCOT_EXIT_MS. */
  leaving?: boolean
}

/** Exit dive length. The parent should keep the component mounted this
 *  long after setting `leaving`. */
export const DRAFT_MASCOT_EXIT_MS = LEAVE_DURATION_MS

function prefersReducedMotion(): boolean {
  return typeof window.matchMedia === 'function' &&
    window.matchMedia('(prefers-reduced-motion: reduce)').matches
}

export function DraftMascot({ size = 88, leaving = false }: Props) {
  const stageRef = useRef<HTMLDivElement>(null)
  // The strip has no padding, so its content box is its full width.
  const stage = useStageMeasure(stageRef, 0)
  // Reduced motion keeps this mascot's body still (read once on mount).
  const [still] = useState(prefersReducedMotion)

  const { wanderRef, handleClick, mascotProps, name } = useMascot({
    maxAmplitude: computeMaxAmplitude(stage.width, size),
    leaving,
    still,
  })

  return (
    <div ref={stageRef} className={styles.draftStage}>
      <div
        ref={wanderRef}
        className={styles.draftBody}
        onClick={handleClick}
        title={name}
      >
        <CraftBotMascot size={size} {...mascotProps} />
      </div>
    </div>
  )
}
