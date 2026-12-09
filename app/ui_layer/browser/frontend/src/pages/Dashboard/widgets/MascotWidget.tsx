import { MascotDisplay, useMascotAgent } from '@mascot'
import { useMascotNarration } from '../../../features/mascot'

export function MascotWidget() {
  const { state } = useMascotAgent()
  const { bubble } = useMascotNarration({ mascotState: state })
  return <MascotDisplay bubble={bubble} />
}
