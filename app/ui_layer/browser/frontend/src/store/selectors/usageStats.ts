import type { RootState } from '../index'

export const selectUsageStats = (state: RootState) =>
  state.usageStats.stats
