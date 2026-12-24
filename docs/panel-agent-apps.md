# Agent Apps in the chat panel

A chat's panel, on its left, shows one thing at a time: its Generative UI
outputs, its browser, or an installed Agent App. The round buttons at the chat's
top left choose: **Outputs** (once the chat has one), **Browser**, and
**Agent Apps**. Pressing the Outputs or Browser button while it is on show
closes the panel, as before.

The Agent Apps button shows the sidebar's Agent Apps cube until the chat has an
app, then that app's icon. If the chat's app is hidden, pressing the button
shows it again directly. Otherwise it opens a menu of the installed apps, styled like the sidebar's Agent Apps flyout, with the chat's current app
highlighted; once the chat has an app the menu ends with **Close**. Picking an app shows it in the
panel and picking another replaces it. **Close** stops the chat having an app
and hides its pane. The list works with the keyboard (Arrow keys, Enter,
Escape). The app fills the pane with no bar above it, as on its own page; the
seam still resizes or closes the panel.

Opening and closing the panel (any content: outputs, browser or app) slide its
content in and out at the panel's open size, with the Agent App page's chat
panel motion (260 ms), whatever the OS reduced-motion setting, as that panel
does; an app keeps showing, without taking input, while it
slides out.

A running app displays its existing interactive view. A stopped app offers
**Launch**. Showing, switching, hiding or closing never launches, stops or
deletes an app; use the app's own management controls for that. The app's own
page reuses the same frame while it remains in the bounded cache.

An Agent App reference's preview also offers **Open in panel**. This only shows
the app: it does not submit a message, add another reference, grant the agent
access, or switch the conversation to the app's backing chat.

## State and lifecycle

Each chat remembers its app in this browser tab's session storage,
`UI_STATE.chat.panelApp(sessionId)` (a project id; '' before one is picked),
and what its panel shows in `UI_STATE.chat.panelMode(sessionId)` ('apps' for the
app). Both survive navigation and reload, but not another device or browser tab.
Names, status, URL, deployment version, icon and theme come from the app
catalog, never from this record.

A deleted app is forgotten after a catalog response that actually arrives, never
because a request failed or the connection dropped; deleting the chat clears it.
New generated outputs and the agent starting to browse take the panel over as
before; picking the app again brings it back with its state. Draft chats have no
Agent Apps button, and neither does an Agent App's own chat: its panel holds
only outputs and the browser.

## Code structure

Paths are relative to `app/ui_layer/browser/frontend/src/`:

- `components/ChatWorkspace/ChatWorkspace.tsx` owns the layout, the round panel
  buttons, resizing, animations and focus restoration. Browser and apps supply
  narrow contracts (`BrowserPanelMode`, `AppsPanelMode`); generated output
  rendering stays in its feature.
- `components/ChatWorkspace/AppPickerButton.tsx` is the Agent Apps button and
  its menu. Chat's `showAgentApps={false}` (the Agent App page) removes it.
- `components/ChatWorkspace/OutputReference.tsx` owns generated-output references
  and their context.
- `features/agentApps/usePanelApps.tsx` reads the project catalog and keeps the
  chat's app id.
- `features/agentApps/AgentAppSurface.tsx` renders app status, construction or the
  running view, shared by the panel and the full app page.
- `features/agentApps/useAgentAppTheme.ts` preserves saved themes and the existing
  `livingui-theme` / `craftbot-theme-request` wire contracts.
- `features/agentApps/frameHost.ts` is the persistent iframe pool. A surface
  acquires an exclusive lease; stale releases cannot hide another owner's frame.
- `features/agentApps/useAgentAppFrame.ts` places a leased frame over its React
  placeholder and cleans up observers, timers, listeners and animation work.
- `features/agentApps/PanelAppContext.ts` exposes the "show this app" action to
  reference chips.

The app page keeps navigation, its backing chat, the theme picker and the
destructive management UI. The backend's project manager, launch locking, port
allocation and WebSocket launch/list messages are unchanged.

## Frame host contract

There is one frame per project in a document and at most five cached frames.
Acquiring an already owned project or a full cache of owned frames returns a
recoverable unavailable state. Releasing a lease hides the frame but retains its
live UI until the cache needs space. Eviction considers only unowned frames;
server stop/delete and catalog reconciliation dispose obsolete frames even when
their React surfaces are absent. Runtime deployment changes update the frame
source; ordinary catalog refreshes do not.

The placement hook tracks ancestor size, scrolling, visibility and clipping. It
follows workspace motion and ancestor CSS transitions with animation frames while
motion is active, rather than polling continuously. Resizing and local modal
interactions suppress frame input. Parent `aria-hidden`/`inert` state hides the
pooled frame even though its DOM lives outside React's panel subtree. The pool
remains below the application's modal layer.

Installed apps keep their separate HTTP(S) origin and existing media delegation.
The localhost rewrite preserves the existing SameSite cookie behavior. Generated
HTML's restricted sandbox is separate and is not reused for installed apps.
Theme replies validate the originating frame window and exact runtime origin;
outgoing messages target that origin. Runtime addresses come from the catalog,
not user-entered URLs or persisted panel state.

A frame `load` event indicates navigation completion, not application health.
The process status remains backend-owned. A slow navigation offers Retry after
20 seconds. Embedding restrictions, redirects, a broken app or a runtime that
cannot be reached from the browser can still prevent display. An app's embedding
policy applies only when it is framed at its own address, without its relay (see
below).

## App view relay

CraftBot frames every app through its own relay (`app/agent_app/framework_view_relay.py`),
one loopback port per app. The app list carries that address as `viewUrl`; an
app without a relay is framed at its own address. So is an app connected by URL
when the browser cannot reach its relay, as in Docker or through an SSH tunnel
that passes on only CraftBot's own ports. The terminal edition frames no app and
starts no relays. The relay is built on the share links' `LanRelay`, and apps and
the framework carry nothing for it:

- The app sees its own page calling it at its own address (`Host` and `Origin`
  are the app's), for an app on this machine and for one connected by URL.
- Only the relay's own page may call it: a foreign `Origin`, a cross-site
  request that is not CraftBot's frame loading the page, a change with no
  `Origin`, or another `Host` is refused before anything is forwarded.
- A cookie the app sets is kept at the relay's address (`Domain`, `Secure` and
  `Partitioned` are dropped, `SameSite=None` becomes `Lax`), so a sign-in made
  in CraftBot's frame holds. A browser shares cookies between every port of this
  machine, so the relay stores each app's under a prefix of that app's own
  (`cb_<hash>_`) and passes on only those, without the prefix. The added script
  does the same for `document.cookie`. No app gets another app's cookies.
- The relayed page is framed by CraftBot's own pages on this machine, whatever
  framing policy the app's own address sends.
- Each app keeps its relay port (host store, kind `view`), because the browser
  keeps saved state per address. When something else holds that port, the app is
  shown at another one until the next start and keeps its claim to its own.
- Stopping a relay ends its open event streams and WebSockets.

**Upgrading.** Apps used to be framed at their own address. What a browser saved
there (`localStorage`, IndexedDB, cookies, camera and microphone permission)
stays at that address and is not carried over to the relay's, so people sign in
to their apps once more, and a page that keeps its data only in the browser
starts empty in CraftBot. That data is still there when the app is opened at its
own address. Data an app keeps on its server is unaffected.

The relay adds one script of CraftBot's own, `/__craftbot/view.js`, as the
first script of the app's page (not of downloads or of HTML the app's own code
fetches). It posts to the frame's parent when the page loads and whenever any of
this changes, and posts it empty when the person leaves the page:

```js
{ type: 'craftbot-view', route, title, heading }
```

- `route`: the page's address inside the app (path, query and hash).
- `title`: `document.title`. `heading`: the page's first visible `<h1>`.

The frame host accepts the message only from a pooled frame's own window and
exact origin, keeps the latest report per frame, and drops it when the frame
navigates or is removed.

A chat message carries the report of the app on screen beside that chat (the
app's own chat, or the app in a chat's panel) as `appView`, with the app's
`path`, `appId` and `name`. A hidden or parked frame sends nothing. The backend
reduces the report to short single-line fields (`app/agent_app/framework_view_note.py`)
and appends one line to the agent's copy of that message:
`[On screen: "<heading or title>" at "<route>"]`, or a longer one naming the app
when it is not the session's own. Nothing else rides on a message. Which app a
session belongs to is said once, in the `<session>` block of the prompt, with
what that line means and how to look further without it. The chat bubble, the stored message
and the memory search keep the person's text alone.

## Verification

Verified on 2026-10-27: TypeScript checking passed and the full 92-test browser
suite passed, including 14 panel tests and the frame-host and cross-origin media
checks. No live app processes, production app data or model calls were used.

From the frontend directory:

```powershell
.\node_modules\.bin\tsc.cmd --noEmit
npm run build
npx playwright test --workers=2
```

When rebuilding a running static-server instance manually, set its backend port
before building (PowerShell: `$env:VITE_BACKEND_PORT = '7926'; npm run build`,
using that instance's actual port). The normal `run.py` launcher supplies this
value automatically. A bare Vite production build omits the direct-backend
WebSocket address and cannot connect through the static server's `/ws` route.

`tests/panel-agent-apps.*` mounts the real chat, app page, Redux store and frame
host against an offline transport and cross-origin fixture apps. Coverage
includes the round buttons and the app list (mouse and keyboard), state
retention, page handoff, explicit launch, process states, independent chats,
reload, failed catalogs, deletion, reference opening, browser/output takeover,
deployment refresh, stalled and background loads, narrow layout and hidden
backing chats. Frame-host tests cover exclusive ownership, stale cleanup,
bounded cache eviction, load tracking and message origins.

Manual checks against a real installed native and supported external app are still
useful for their own authentication, responsive layout, permission prompts and
deployment behavior; automated fixtures do not exercise production app data or
start real app processes.
