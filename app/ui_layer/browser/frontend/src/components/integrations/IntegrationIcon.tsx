import React from 'react'
import * as LucideIcons from 'lucide-react'
import { Globe } from 'lucide-react'
import {
  Gmail,
  Slack,
  Notion,
  GitHubDark,
  GitHubLight,
  Discord,
  Dropbox,
  LinkedIn,
  Messenger,
  Obsidian,
  Stripe,
  Twitter,
  Telegram,
  WhatsApp,
  GoogleCalendar,
  GoogleDrive,
  YouTube,
  MicrosoftOutlook,
  PostHog,
  Supabase,
} from '@ridemountainpig/svgl-react'
import { useTheme } from '../../contexts/ThemeContext'
import styles from './IntegrationIcon.module.css'

// An integration's brand logo: the Settings integration list and the chat's
// action rows (an integration's action shows its logo) render the same one.

// Full-color SVGL brand components (@ridemountainpig/svgl-react) keyed by
// integration id. GitHub is monochrome and handled separately (theme-matched
// light/dark variant), so it is not in this map.
type SvglIcon = (props: React.SVGProps<SVGSVGElement>) => React.JSX.Element
const SVGL_BY_ID: Record<string, SvglIcon> = {
  gmail: Gmail,
  slack: Slack,
  notion: Notion,
  discord: Discord,
  dropbox: Dropbox,
  linkedin: LinkedIn,
  messenger: Messenger,
  obsidian: Obsidian,
  stripe: Stripe,
  twitter: Twitter,
  telegram_bot: Telegram,
  telegram_user: Telegram,
  whatsapp_web: WhatsApp,
  whatsapp_business: WhatsApp,
  google_calendar: GoogleCalendar,
  google_drive: GoogleDrive,
  google_youtube: YouTube,
  outlook: MicrosoftOutlook,
  posthog: PostHog,
  supabase: Supabase,
}

// Integration icon component. Lookup order:
//   1. SVGL brand component keyed by integration id (the standard for every
//      brand SVGL ships; GitHub resolves to a theme-matched variant).
//   2. Hand-crafted brand SVG for the brands SVGL doesn't carry
//      (jira, hubspot, line, lark, google_docs, wechat, composio), keyed by the backend
//      ``icon``.
//   3. Lucide icon by the backend ``icon`` name (e.g. Outlook's "Inbox").
//   4. Generic globe fallback.
export const IntegrationIcon = ({ id, icon, size = 20 }: { id: string; icon?: string; size?: number }) => {
  const { theme } = useTheme()

  // 1. SVGL. GitHub's mark is monochrome: pick the variant that shows against
  //    the active theme (GitHubDark = white mark for dark UI, GitHubLight = dark
  //    mark for light UI).
  const svgl: SvglIcon | undefined =
    id === 'github'
      ? (theme === 'dark' ? GitHubDark : GitHubLight)
      : SVGL_BY_ID[id]
  if (svgl) {
    const Logo = svgl
    return (
      <span className={styles.logo}>
        <Logo width={size} height={size} />
      </span>
    )
  }

  // 2. Hand-crafted brand SVGs — only for brands SVGL doesn't have.
  const icons: Record<string, React.ReactNode> = {
    google_docs: (
      <svg width={size} height={size} viewBox="0 0 24 24" fill="none">
        <path d="M5 2h9l5 5v13a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2z" fill="#4285F4"/>
        <path d="M14 2v5h5l-5-5z" fill="#A1C2FA"/>
        <rect x="6" y="11" width="12" height="1.2" rx="0.6" fill="#fff"/>
        <rect x="6" y="14" width="12" height="1.2" rx="0.6" fill="#fff"/>
        <rect x="6" y="17" width="9" height="1.2" rx="0.6" fill="#fff"/>
      </svg>
    ),
    line: (
      <svg width={size} height={size} viewBox="0 0 24 24" fill="#06C755">
        <path d="M19.365 9.863c.349 0 .63.285.63.631 0 .345-.281.63-.63.63H17.61v1.125h1.755c.349 0 .63.283.63.63 0 .344-.281.629-.63.629h-2.386c-.345 0-.627-.285-.627-.629V8.108c0-.345.282-.63.63-.63h2.386c.346 0 .627.285.627.63 0 .349-.281.63-.63.63H17.61v1.125h1.755zm-3.855 3.016c0 .27-.174.51-.432.596-.064.021-.133.031-.199.031-.211 0-.391-.09-.51-.25l-2.443-3.317v2.94c0 .344-.279.629-.631.629-.346 0-.626-.285-.626-.629V8.108c0-.27.173-.51.43-.595.06-.023.136-.033.194-.033.195 0 .375.104.495.254l2.462 3.33V8.108c0-.345.282-.63.63-.63.345 0 .63.285.63.63v4.771zm-5.741 0c0 .344-.282.629-.631.629-.345 0-.627-.285-.627-.629V8.108c0-.345.282-.63.63-.63.346 0 .628.285.628.63v4.771zm-2.466.629H4.917c-.345 0-.63-.285-.63-.629V8.108c0-.345.285-.63.63-.63.348 0 .63.285.63.63v4.141h1.756c.348 0 .629.283.629.63 0 .344-.282.629-.629.629M24 10.314C24 4.943 18.615.572 12 .572S0 4.943 0 10.314c0 4.811 4.27 8.842 10.035 9.608.391.082.923.258 1.058.59.12.301.079.766.038 1.08l-.164 1.02c-.045.301-.24 1.186 1.049.645 1.291-.539 6.916-4.078 9.436-6.975C23.176 14.393 24 12.458 24 10.314"/>
      </svg>
    ),
    // Composio's own mark (logos.composio.dev), on its black tile.
    composio: (
      <svg width={size} height={size} viewBox="0 0 180 180">
        <rect width="180" height="180" rx="36" fill="#000"/>
        <path fill="#31aaff" d="M91.3 90Q91.3 91 91.3 105.1A0.6 0.5 -1.8 0 0 91.9 105.6Q113.9 103.9 132.3 102.6Q139.3 102 141.4 103.4C145.8 106.3 146.3 109.1 146.3 114.8Q146.4 126.1 146.2 128.7C145.9 132.8 143.1 135.2 139.1 136.9Q131 140.7 104 153.2Q100.6 154.7 99.4 155.1A4.4 4.1 33.5 0 1 98.3 155.2Q89.8 155.6 87.6 147.2A1.1 1.1 -55 0 1 87.6 146.9L87.5 132.4A0.3 0.3 0 0 0 87.1 132.1Q78.6 133.8 72.5 135.1Q64 136.8 60.7 130.6Q59.3 127.7 59.4 122.8Q59.5 119 59.4 112.4A0.4 0.3 87.7 0 0 59.1 112.1L41.5 112.9A2.9 2.8 52.2 0 1 40.5 112.7Q36.8 111.4 34.9 108.2Q33.7 106.4 33.7 101.1Q33.7 100.1 33.7 90Q33.7 79.8 33.7 78.8Q33.7 73.5 34.9 71.7Q36.8 68.5 40.5 67.2A2.9 2.8 -52.2 0 1 41.5 67L59.1 67.8A0.4 0.3 -87.7 0 0 59.4 67.5Q59.5 60.9 59.4 57.1Q59.3 52.2 60.7 49.4Q64 43.1 72.5 44.8Q78.6 46.1 87.1 47.8A0.3 0.3 0 0 0 87.5 47.5L87.6 33A1.1 1.1 55 0 1 87.6 32.7Q89.8 24.4 98.4 24.7A4.4 4.1 -33.5 0 1 99.4 24.8Q100.6 25.2 104 26.7Q131 39.3 139.1 43C143.1 44.8 145.9 47.1 146.2 51.2Q146.4 53.8 146.3 65.2C146.3 70.8 145.8 73.7 141.4 76.5Q139.3 77.9 132.3 77.3Q113.9 76 91.9 74.3A0.6 0.5 1.8 0 0 91.3 74.8Q91.3 88.9 91.3 90ZM92.1 52.7A0.6 0.6 0 0 0 91.3 53.3L91.3 69.9A0.7 0.7 0 0 0 92 70.6Q119.8 72.5 134.8 73.8Q137.9 74.1 139.1 73.4C142.9 71.4 143.2 67.5 142.6 63.5A0.8 0.8 1.8 0 0 142 62.9L92.1 52.7ZM64 72.3A0.6 0.6 0 0 0 63.3 73L63.3 107A0.6 0.6 0 0 0 64 107.6L87 106A0.6 0.6 0 0 0 87.5 105.4L87.5 74.5A0.6 0.6 0 0 0 87 73.9L64 72.3ZM92.1 127.2L141.9 117.1A0.8 0.8 -1.7 0 0 142.6 116.4C143.2 112.5 142.9 108.6 139.1 106.6Q137.9 105.9 134.8 106.2Q119.8 107.4 92 109.3A0.7 0.7 0 0 0 91.4 110L91.4 126.5A0.6 0.6 0 0 0 92.1 127.2Z"/>
      </svg>
    ),
    // Simple Icons "evernote" mark (CC0), in Evernote green.
    evernote: (
      <svg width={size} height={size} viewBox="0 0 24 24" fill="#00A82D">
        <path d="M8.222 5.393c0 .239-.02.637-.256.895-.257.24-.652.259-.888.259H4.552c-.73 0-1.165 0-1.46.04-.159.02-.356.1-.455.14-.04.019-.04 0-.02-.02L8.38.796c.02-.02.04-.02.02.02-.04.099-.118.298-.138.457-.04.298-.04.736-.04 1.472v2.647zm5.348 17.869c-.67-.438-1.026-1.015-1.164-1.373a2.924 2.924 0 01-.217-1.095 3.007 3.007 0 013-3.004c.493 0 .888.398.888.895a.88.88 0 01-.454.776c-.099.06-.237.1-.336.12-.098.02-.473.06-.65.218-.198.16-.356.418-.356.697 0 .298.118.577.316.776.355.358.829.557 1.342.557a2.436 2.436 0 002.427-2.447c0-1.214-.809-2.29-1.875-2.766-.158-.08-.414-.14-.651-.2a8.04 8.04 0 00-.592-.1c-.829-.1-2.901-.755-3.04-2.605 0 0-.611 2.785-1.835 3.54-.118.06-.276.12-.454.16-.177.04-.374.06-.434.06-1.993.12-4.105-.517-5.565-2.03 0 0-.987-.815-1.5-3.103-.118-.558-.355-1.553-.493-2.488-.06-.338-.08-.597-.099-.836 0-.975.592-1.631 1.342-1.73h4.026c.69 0 1.086-.18 1.342-.42.336-.317.415-.775.415-1.312V1.354C9.05.617 9.703 0 10.669 0h.474c.197 0 .434.02.651.04.158.02.296.06.533.12 1.204.298 1.46 1.532 1.46 1.532s2.27.398 3.415.597c1.085.199 3.77.378 4.282 3.104 1.204 6.487.474 12.775.415 12.775-.849 6.129-5.901 5.83-5.901 5.83a4.1 4.1 0 01-2.428-.736zm4.54-13.034c-.652-.06-1.204.2-1.402.697-.04.1-.079.219-.059.278.02.06.06.08.099.1.237.12.631.179 1.204.239.572.06.967.1 1.223.06.04 0 .08-.02.119-.08.04-.06.02-.18.02-.28-.06-.536-.553-.934-1.204-1.014z"/>
      </svg>
    ),
    // Higgsfield mark (svg-logos "higgsfield-icon", CC0), in its brand colors.
    higgsfield: (
      <svg width={size} height={size} viewBox="0 0 256 256">
        <path fill="#dafd55" d="M64 0h128c35.346 0 64 28.654 64 64v128c0 35.346-28.654 64-64 64H64c-35.346 0-64-28.654-64-64V64C0 28.654 28.654 0 64 0"/>
        <path fill="#1a1a1a" d="m214.838 126.297l-.165-1.876c-1.569-18.013-12.871-51.9-44.224-51.9c-23.266 0-40.842 23.816-56.353 44.813c-12.377 16.816-23.1 31.241-34.9 31.241c-3.136-.34-7.178-1.963-9.652-5.633c-2.228-3.33-2.805-7.597-1.651-12.72c1.814-8.109 12.211-15.621 23.183-23.645c6.022-4.267 12.212-8.792 16.502-13.145c12.377-12.377 18.647-21.34 18.647-35.765s-7.673-21.597-14.108-24.67c-12.872-6.145-31.764-2.56-43.81 8.197c-1.814 1.708-3.63 3.328-5.282 4.864C50.897 57.241 42.73 64.84 24 59.032v23.389c24.834 11.354 45.71-10.33 53.63-20.315c6.105-6.573 12.54-10.415 17.327-10.415h.249c2.145.086 3.96.94 5.281 2.477c2.145 2.562 2.97 5.55 2.557 8.877c-.908 7.001-7.921 15.194-20.792 24.157c-15.1 10.5-40.345 28.084-42.327 50.192c-1.486 15.879 6.435 31.756 18.812 37.9c28.877 14.17 46.452-10.243 65.097-36.022c14.274-19.89 27.805-38.754 46.617-38.754c16.913 0 23.183 14.511 23.183 23.646v1.793l-1.65.34c-41.005 7.513-63.365 47.291-63.365 65.643S143.635 226 162.116 226c21.618 0 48.349-19.121 52.64-72.898l.165-1.963H232V126.3h-17.162zm-22.36 27.57c-3.299 32.181-19.224 47.206-28.877 47.206c-4.373 0-10.477-3.757-10.477-10.755c0-7.852 11.303-31.669 36.714-38.753l2.97-.768l-.33 3.073z"/>
      </svg>
    ),
    // monday.com mark (svg-logos "monday-icon", CC0), in its brand colors.
    monday: (
      <svg width={size} height={size} viewBox="0 0 256 156">
        <path fill="#F62B54" d="M31.846 153.489a31.97 31.97 0 0 1-27.86-16.167a30.91 30.91 0 0 1 .875-31.823l57.373-90.096A31.99 31.99 0 0 1 90.556.015a31.93 31.93 0 0 1 27.41 16.896c5.349 10.113 4.68 22.28-1.725 31.774L58.904 138.78a31.98 31.98 0 0 1-27.058 14.709"/>
        <path fill="#FFCC00" d="M130.256 153.488c-11.572 0-22.22-6.187-27.812-16.13a30.81 30.81 0 0 1 .875-31.737l57.264-89.89A31.94 31.94 0 0 1 188.93.016c11.669.255 22.244 6.782 27.592 16.993a30.81 30.81 0 0 1-2.066 31.92l-57.252 89.889a31.93 31.93 0 0 1-26.948 14.671"/>
        <ellipse cx="226.466" cy="125.324" fill="#00CA72" rx="29.538" ry="28.918"/>
      </svg>
    ),
    // Simple Icons "wechat" mark (CC0), in WeChat green.
    wechat: (
      <svg width={size} height={size} viewBox="0 0 24 24" fill="#07C160">
        <path d="M8.691 2.188C3.891 2.188 0 5.476 0 9.53c0 2.212 1.17 4.203 3.002 5.55a.59.59 0 0 1 .213.665l-.39 1.48c-.019.07-.048.141-.048.213 0 .163.13.295.29.295a.326.326 0 0 0 .167-.054l1.903-1.114a.864.864 0 0 1 .717-.098 10.16 10.16 0 0 0 2.837.403c.276 0 .543-.027.811-.05-.857-2.578.157-4.972 1.932-6.446 1.703-1.415 3.882-1.98 5.853-1.838-.576-3.583-4.196-6.348-8.596-6.348zM5.785 5.991c.642 0 1.162.529 1.162 1.18a1.17 1.17 0 0 1-1.162 1.178A1.17 1.17 0 0 1 4.623 7.17c0-.651.52-1.18 1.162-1.18zm5.813 0c.642 0 1.162.529 1.162 1.18a1.17 1.17 0 0 1-1.162 1.178 1.17 1.17 0 0 1-1.162-1.178c0-.651.52-1.18 1.162-1.18zm5.34 2.867c-1.797-.052-3.746.512-5.28 1.786-1.72 1.428-2.687 3.72-1.78 6.22.942 2.453 3.666 4.229 6.884 4.229.826 0 1.622-.12 2.361-.336a.722.722 0 0 1 .598.082l1.584.926a.272.272 0 0 0 .14.047c.134 0 .24-.111.24-.247 0-.06-.023-.12-.038-.177l-.327-1.233a.582.582 0 0 1-.023-.156.49.49 0 0 1 .201-.398C23.024 18.48 24 16.82 24 14.98c0-3.21-2.931-5.837-6.656-6.088V8.89c-.135-.01-.27-.027-.407-.03zm-2.53 3.274c.535 0 .969.44.969.982a.976.976 0 0 1-.969.983.976.976 0 0 1-.969-.983c0-.542.434-.982.97-.982zm4.844 0c.535 0 .969.44.969.982a.976.976 0 0 1-.969.983.976.976 0 0 1-.969-.983c0-.542.434-.982.969-.982z"/>
      </svg>
    ),
    lark: (
      <svg width={size} height={size} viewBox="0 0 24 24" fill="none">
        <defs>
          <linearGradient id="larkGrad" x1="0%" y1="0%" x2="100%" y2="100%">
            <stop offset="0%" stopColor="#00D6B9"/>
            <stop offset="50%" stopColor="#00B8E0"/>
            <stop offset="100%" stopColor="#3370FF"/>
          </linearGradient>
        </defs>
        <rect x="2" y="2" width="20" height="20" rx="4.5" fill="url(#larkGrad)"/>
        <path d="M7.5 9.2c0-.66.54-1.2 1.2-1.2h6.4c.66 0 1.2.54 1.2 1.2v2.4c0 1.66-1.34 3-3 3H10.6l-2.6 2.2c-.3.25-.5.05-.5-.3v-7.3z" fill="#fff"/>
      </svg>
    ),
    jira: (
      <svg width={size} height={size} viewBox="0 0 24 24" fill="#0052CC">
        <path d="M11.571 11.513H0a5.218 5.218 0 0 0 5.232 5.215h2.13v2.057A5.215 5.215 0 0 0 12.575 24V12.518a1.005 1.005 0 0 0-1.005-1.005z"/>
        <path d="M6.348 6.349H-5.224a5.218 5.218 0 0 0 5.232 5.215h2.13v2.057a5.215 5.215 0 0 0 5.215 5.215V7.354a1.005 1.005 0 0 0-1.005-1.005z" transform="translate(5.224)"/>
        <path d="M11.571 0H0a5.218 5.218 0 0 0 5.232 5.215h2.13v2.057A5.215 5.215 0 0 0 12.575 12.487V1.005A1.005 1.005 0 0 0 11.571 0z" transform="translate(.348 1.164)"/>
      </svg>
    ),
    hubspot: (
      <svg width={size} height={size} viewBox="0 0 24 24" fill="none">
        {/* Connector lines end on the ring stroke centerline (r=5.5 from ring center),
            so the ring draws OVER the line end and the hole stays clean. */}
        <line x1="4" y1="4" x2="11.1" y2="11.1" stroke="#FF7A59" strokeWidth="2.5" strokeLinecap="round"/>
        <line x1="17.5" y1="3" x2="17.5" y2="10.1" stroke="#FF7A59" strokeWidth="2.5" strokeLinecap="round"/>
        <line x1="8" y1="21.5" x2="11" y2="18.7" stroke="#FF7A59" strokeWidth="2.5" strokeLinecap="round"/>
        {/* Main ring (donut) — fill="none" + stroke creates the visible hole */}
        <circle cx="15" cy="15" r="5.5" stroke="#FF7A59" strokeWidth="2.5" fill="none"/>
        {/* Satellite dots */}
        <circle cx="4" cy="4" r="2.5" fill="#FF7A59"/>
        <circle cx="17.5" cy="3" r="2.2" fill="#FF7A59"/>
        <circle cx="8" cy="21.5" r="2.2" fill="#FF7A59"/>
      </svg>
    ),
  }
  if (icon && icons[icon]) {
    return <span className={styles.logo}>{icons[icon]}</span>
  }
  if (icons[id]) {
    return <span className={styles.logo}>{icons[id]}</span>
  }

  // 3. Lucide fallback for non-brand icons (e.g. Outlook's "Inbox").
  if (icon) {
    const lucideMap = LucideIcons as unknown as Record<string, React.ComponentType<{ size?: number }>>
    const LucideIcon = lucideMap[icon]
    if (LucideIcon) {
      return <span className={styles.logo}><LucideIcon size={size} /></span>
    }
  }

  // 4. Generic fallback.
  return <span className={styles.logo}><Globe size={size} /></span>
}
