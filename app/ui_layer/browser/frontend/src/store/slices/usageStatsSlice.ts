import { createSlice, PayloadAction } from '@reduxjs/toolkit'
import type { UsageStats } from '../../types'
import { register } from '../socket/messageRegistry'

// Settings > Data & Statistics: uptime and LLM usage per period, as the
// backend last reported them (null until the first reply).
interface UsageStatsState {
  stats: UsageStats | null
}

const initialState: UsageStatsState = {
  stats: null,
}

const usageStatsSlice = createSlice({
  name: 'usageStats',
  initialState,
  reducers: {
    setUsageStats(state, action: PayloadAction<UsageStats>) {
      state.stats = action.payload
    },
  },
})

const { setUsageStats } = usageStatsSlice.actions
export default usageStatsSlice.reducer

// --- inbound message handlers --------------------------------------------

register('usage_stats_get', (data, dispatch) => {
  dispatch(setUsageStats(data as UsageStats))
})
