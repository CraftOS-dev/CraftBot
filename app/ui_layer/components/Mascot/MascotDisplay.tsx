import { useRef, type CSSProperties } from 'react'
import { CraftBotMascot } from './CraftBotMascot'
import { MascotBackground } from './MascotBackground'
import { SpeechBubble } from './SpeechBubble'
import { useStageMeasure } from './useStageMeasure'
import { useMascot } from './useMascot'
import { useWheelZoom } from './useWheelZoom'
import {
  STAGE_EDGE_PADDING_PX,
  computeMascotSize,
  computeMaxAmplitude,
  computeMinCoverZoom,
} from './mascotEngine'
import type { NarrationContent } from './types'
import styles from './Mascot.module.css'

interface Props {
  /** What the speech bubble says; null hides it. The host app derives it
   *  from its own activity feed (the browser uses useMascotNarration). */
  bubble: NarrationContent | null
  /** Pixel size for the mascot SVG. Omit to size it from the stage — see
   *  computeMascotSize; an explicit value pins it and stops it scaling. */
  mascotSize?: number
}

// Zoom configuration for the stage's scroll-to-zoom interaction.
//   - max=1 caps zoom-in at the design baseline (user can only scroll
//     to shrink, not enlarge past the intended scene scale).
//   - min is only the ABSOLUTE floor — the effective floor is raised per
//     stage size by computeMinCoverZoom so zooming out can never shrink
//     the scene below stage coverage (empty stage showing around it).
//   - initial < max so the scene starts slightly pulled-back, giving
//     the mascot some breathing room against the background on first
//     paint. The user can still wheel up to max=1 for the baseline view.
const STAGE_ZOOM = {
  min: 0.40,
  max: 1,
  step: 0.1,
  initial: 0.8,
} as const

export function MascotDisplay({ bubble, mascotSize: mascotSizeOverride }: Props) {
  // ── Stage measurement → mascot size + wander amplitude ─────────────
  // The mascot is sized from the stage's HEIGHT, the same dimension the
  // background scene is anchored to, so the character keeps its scale
  // relative to the world as the widget is resized. Amplitude then follows
  // from both: a bigger mascot has correspondingly less room to wander.
  const stageRef = useRef<HTMLDivElement>(null)
  const stage = useStageMeasure(stageRef)
  const mascotSize = mascotSizeOverride ?? computeMascotSize(stage.height)
  const maxAmplitude = computeMaxAmplitude(stage.width, mascotSize)

  // ── Stage scroll-to-zoom ───────────────────────────────────────────
  // useWheelZoom binds the wheel listener (non-passive) and clamps the
  // returned zoom value. The floor is dynamic: never below what keeps
  // the scene covering the stage at its current measured size (the
  // measure hook returns the content box, so the padding is added back
  // to get the client box the scene actually spans). The hook re-clamps
  // whenever the bounds change, so widening the widget while zoomed out
  // pushes the zoom back up instead of exposing empty stage.
  const coverZoom = computeMinCoverZoom(
    stage.width + 2 * STAGE_EDGE_PADDING_PX,
    stage.height + 2 * STAGE_EDGE_PADDING_PX,
  )
  const minZoom = Math.min(STAGE_ZOOM.max, Math.max(STAGE_ZOOM.min, coverZoom))
  const zoom = useWheelZoom(stageRef, {
    ...STAGE_ZOOM,
    min: minZoom,
    initial: Math.min(Math.max(STAGE_ZOOM.initial, minZoom), STAGE_ZOOM.max),
  })

  // ── Behavior ───────────────────────────────────────────────────────
  // The shared live-mascot behavior (see useMascot): wanders while
  // awake, sleeps with the agent, wakes on click, jumps in place while
  // the agent waits on a reply.
  const { wanderRef, handleClick, bubbleSide, mascotProps } = useMascot({ maxAmplitude })

  return (
    <div className={styles.display}>
      <div
        ref={stageRef}
        className={styles.stage}
        // --mascot-zoom is the user's wheel-zoom value. Both .mascotLayer
        // and the background images (.bgDay/.bgNight) scale by it around
        // stage center, so the mascot keeps its place in the scene as the
        // user zooms (see Mascot.module.css).
        style={{ '--mascot-zoom': zoom } as CSSProperties}
      >
        {/* Decorative scene behind the mascot. z-index:0 (mascotLayer
            is z-index:2) + pointer-events:none so it doesn't interfere
            with clicks or the wheel-to-zoom handler on the stage. */}
        <MascotBackground />
        <div
          className={styles.mascotLayer}
          style={{ width: mascotSize, height: mascotSize }}
        >
          <div
            ref={wanderRef}
            className={styles.wander}
            onClick={handleClick}
            role="button"
            tabIndex={0}
            aria-label="Pet the mascot"
            onKeyDown={(e) => {
              if (e.key === 'Enter' || e.key === ' ') {
                e.preventDefault()
                handleClick()
              }
            }}
          >
            {/* Passive wrapper: groups the character and its speech
                bubble and anchors the bubble's absolute position. The
                zoom scale is NOT applied here; it lives on .mascotLayer
                so the hop translate scales with the scene (see
                Mascot.module.css). */}
            <div className={styles.zoomLayer}>
              <CraftBotMascot size={mascotSize} {...mascotProps} />
              <SpeechBubble content={bubble} side={bubbleSide} />
            </div>
          </div>
        </div>
      </div>
    </div>
  )
}
