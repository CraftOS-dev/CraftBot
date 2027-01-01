import React from 'react'
import {
  Settings,
  Brain,
  Waypoints,
  Cpu,
  Plug,
  Package,
  Globe,
  Box,
  KeyRound,
  Shield,
  Smartphone,
  BarChart3,
} from 'lucide-react'

export type SettingsCategory =
  | 'general'
  | 'proactive'
  | 'memory'
  | 'model'
  | 'mcps'
  | 'skills'
  | 'integrations'
  | 'credentials'
  | 'security'
  | 'phone'
  | 'agent_app'
  | 'statistics'

export interface SettingsCategoryItem {
  id: SettingsCategory
  // Display label is rendered from i18n (settings:nav.<id>) in SettingsPage.
  icon: React.ReactNode
}

// --- Multi-account integrations (Manage modal) ------------

// One account row in a multi-account integration's ``integration_info``
// payload (and in the accounts-mutation result broadcasts).
export interface ManagedAccount {
  identity: string
  alias: string | null
  isPrimary: boolean
  listen: boolean
  // 'needs_relink': the service refused the login, the user has to reconnect.
  // whatsapp_web also reports its live session: 'connected' | 'launching' |
  // 'reconnecting' | 'failed' | 'stopped'. Absent otherwise.
  sessionState?: string
}

// Locally staged (uncommitted) edits for one integration's accounts.
// Keyed by integration id in component state; committed as a single
// ``integration_apply_account_changes`` request on "Save changes".
export interface StagedAccountEdits {
  // Identities marked for disconnect on save.
  disconnect: string[]
  // Staged new primary identity; null = keep the real primary.
  primary: string | null
  // Staged alias overrides, keyed by identity (null clears the alias).
  aliases: Record<string, string | null>
  // Staged listen-flag overrides, keyed by identity.
  listen: Record<string, boolean>
}

// ``changes`` payload of an ``integration_apply_account_changes`` request.
export interface AccountChanges {
  disconnect: string[]
  primary: string | null
  aliases: Record<string, string | null>
  listen: Record<string, boolean>
}

// Result broadcast for ``integration_accounts_add``. Broadcast to every
// connected client — correlate by requestId before treating as your own.
export interface IntegrationAccountsAddResult {
  id: string
  requestId: string
  ok: boolean
  message?: string
  accounts?: ManagedAccount[]
}

// Result broadcast for ``integration_apply_account_changes``.
export interface IntegrationApplyAccountChangesResult {
  id: string
  requestId: string
  ok: boolean
  accounts?: ManagedAccount[]
  error?: string
}

export const categories: SettingsCategoryItem[] = [
  {
    id: 'general',
    icon: React.createElement(Settings, { size: 18 }),
  },
  {
    id: 'proactive',
    icon: React.createElement(Brain, { size: 18 }),
  },
  {
    id: 'memory',
    icon: React.createElement(Waypoints, { size: 18 }),
  },
  {
    id: 'model',
    icon: React.createElement(Cpu, { size: 18 }),
  },
  {
    id: 'mcps',
    icon: React.createElement(Plug, { size: 18 }),
  },
  {
    id: 'skills',
    icon: React.createElement(Package, { size: 18 }),
  },
  {
    id: 'integrations',
    icon: React.createElement(Globe, { size: 18 }),
  },
  {
    id: 'credentials',
    icon: React.createElement(KeyRound, { size: 18 }),
  },
  {
    id: 'security',
    icon: React.createElement(Shield, { size: 18 }),
  },
  {
    id: 'phone',
    icon: React.createElement(Smartphone, { size: 18 }),
  },
  {
    id: 'agent_app',
    icon: React.createElement(Box, { size: 18 }),
  },
  {
    id: 'statistics',
    icon: React.createElement(BarChart3, { size: 18 }),
  },
]
