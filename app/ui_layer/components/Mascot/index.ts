export { CraftBotMascot } from './CraftBotMascot'
export { DraftMascot, DRAFT_MASCOT_EXIT_MS } from './DraftMascot'
export { LoadingMascot } from './LoadingMascot'
export { StandingMascot } from './StandingMascot'
export {
  ACCENT_COLORS,
  BODY_COLORS,
  ORIGINAL_COLORS,
  isOriginal,
  mascotIcon,
  mascotStyleSheet,
  readMascotColors,
} from './mascotColors'
export type { MascotColors } from './mascotColors'
export { MascotAgentContext, useMascotAgent } from './agentContext'
export { useMascot } from './useMascot'
export { useStageMeasure } from './useStageMeasure'
export { useMascotBehavior } from './useMascotBehavior'
export { useCursorEyeTracking } from './useCursorEyeTracking'
export { POSES, getPose } from './poses'
export { transition as mascotTransition, INITIAL_STATE as MASCOT_INITIAL_STATE, prefersReducedMotion } from './mascotEngine'
export type {
  MascotState,
  MascotPose,
  MascotStateSnapshot,
} from './types'
export type { MascotOptions, MascotBinding } from './useMascot'
export type { BehaviorInputs, BehaviorOutputs } from './useMascotBehavior'
export type { Phase, EngineState, EngineEvent, ReactionKind, IdleMode } from './mascotEngine'
