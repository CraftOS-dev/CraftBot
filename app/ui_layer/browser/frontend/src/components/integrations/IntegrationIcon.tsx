import React from 'react'
import * as LucideIcons from 'lucide-react'
import { Globe } from 'lucide-react'
import {
  Cloudflare,
  ClickUp,
  Discord,
  Dropbox,
  Asana,
  Figma,
  GitHubDark,
  GitHubLight,
  LinkedIn,
  MicrosoftOutlook,
  Notion,
  Obsidian,
  Slack,
  Stripe,
  Supabase,
  Telegram,
  VercelDark,
  VercelLight,
  WhatsApp,
  XDark,
  XLight,
  YouTube,
} from '@ridemountainpig/svgl-react'
import { useTheme } from '../../contexts/ThemeContext'
import styles from './IntegrationIcon.module.css'

// An integration's brand logo: the Settings integration list and the chat's
// action rows (an integration's action shows its logo) render the same one.
// Every integration needs one (tests/test_integration_logos.py): the brand's
// current logo, from SVGL or as a file in ./icons, and never a redrawn one.

type SvglIcon = (props: React.SVGProps<SVGSVGElement>) => React.JSX.Element
const SVGL_BY_ID: Record<string, SvglIcon> = {
  cloudflare: Cloudflare,
  clickup: ClickUp,
  discord: Discord,
  dropbox: Dropbox,
  asana: Asana,
  figma: Figma,
  google_youtube: YouTube,
  linkedin: LinkedIn,
  notion: Notion,
  obsidian: Obsidian,
  outlook: MicrosoftOutlook,
  slack: Slack,
  stripe: Stripe,
  supabase: Supabase,
  telegram_bot: Telegram,
  telegram_user: Telegram,
  whatsapp_business: WhatsApp,
  whatsapp_web: WhatsApp,
}

// Single-colour marks: the first is for the dark theme, the second for light.
const SVGL_BY_THEME: Record<string, [SvglIcon, SvglIcon]> = {
  github: [GitHubDark, GitHubLight],
  twitter: [XDark, XLight],
  vercel: [VercelDark, VercelLight],
}

// The brands SVGL lacks, or has an old logo of, one file per integration id
// (sources and licenses in icons/NOTICE.md). Drawn inline, so a single-colour
// mark (fill="currentColor") follows the theme's text colour.
const RAW = import.meta.glob('./icons/*.svg', { query: '?raw', import: 'default', eager: true }) as Record<string, string>
const SAME_LOGO: Record<string, string> = { lark_calendar: 'lark', lark_drive: 'lark' }

// ``icon`` is the backend's lucide name, for an integration without a logo.
export const IntegrationIcon = ({ id, icon, size = 20 }: { id: string; icon?: string; size?: number }) => {
  const { theme } = useTheme()
  const box = { width: size, height: size }

  const file = RAW[`./icons/${SAME_LOGO[id] ?? id}.svg`]
  if (file) {
    return <span className={styles.logo} style={box} dangerouslySetInnerHTML={{ __html: file }} />
  }
  const Logo = SVGL_BY_ID[id] ?? SVGL_BY_THEME[id]?.[theme === 'dark' ? 0 : 1]
  if (Logo) return <span className={styles.logo} style={box}><Logo /></span>

  const lucide = LucideIcons as unknown as Record<string, React.ComponentType<{ size?: number }>>
  const Icon = (icon && lucide[icon]) || Globe
  return <span className={`${styles.logo} ${styles.generic}`} style={box}><Icon size={size} /></span>
}
