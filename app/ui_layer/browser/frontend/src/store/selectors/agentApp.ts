import type { RootState } from '../index'

export const selectAgentAppCatalogLoaded = (state: RootState) => state.agentApp.framework.hasSnapshot
