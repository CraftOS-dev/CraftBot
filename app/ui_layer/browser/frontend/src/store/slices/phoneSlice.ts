import { createSlice, PayloadAction } from '@reduxjs/toolkit'
import { register } from '../socket/messageRegistry'

/** Settings → Phone (app/phone/access.py). Shared with the terminal client. */

export interface PhoneDevice {
  id: string
  name: string
  /** Unix seconds. */
  createdAt: number
  seenAt: number
  /** It takes notifications. */
  notifications: boolean
}

export interface PhoneAccessState {
  enabled: boolean
  status: 'off' | 'starting' | 'on' | 'error'
  error: string
  /** The address phones use; empty until it is open. */
  url: string
  /** The user's own https address; empty for the automatic one. */
  ownAddress: string
  /** Where an own address has to lead on this computer. */
  port: number
  devices: PhoneDevice[]
}

/** Reply to `phone_pair`: what connects one phone. */
export interface PhonePairing {
  code: string
  url: string
  /** Unix seconds. */
  expiresAt: number
  /** The QR code: rows of "1" (dark) and "0". */
  qr: string[]
}

const initialState: PhoneAccessState & { hasLoaded: boolean } = {
  hasLoaded: false,
  enabled: false,
  status: 'off',
  error: '',
  url: '',
  ownAddress: '',
  port: 0,
  devices: [],
}

const phoneSlice = createSlice({
  name: 'phone',
  initialState,
  reducers: {
    setPhoneAccess: (_state, action: PayloadAction<PhoneAccessState>) => ({ ...action.payload, hasLoaded: true }),
  },
})

export const { setPhoneAccess } = phoneSlice.actions
export default phoneSlice.reducer

register('phone_state', (data, dispatch) => {
  dispatch(setPhoneAccess(data as PhoneAccessState))
})
