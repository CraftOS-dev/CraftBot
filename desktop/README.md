# CraftBot desktop app

CraftBot in its own window, with a tray icon: Rust and
[Tauri 2](https://v2.tauri.app), using the system webview (WebView2 on
Windows, WKWebView on macOS, WebKitGTK on Linux). The binary is about 8 MB.

## How it works

The window shows the UI the running agent already serves (the address in
`ui.json`, normally `http://localhost:7925`). Nothing of the UI is bundled
here, so the app always shows the version the agent runs, and the backend's
origin checks (`app/ui_layer/adapters/ws_auth.py`) see the loopback origin
they already allow. Agent Apps stay cross-origin frames on their own ports,
as in a browser.

Until CraftBot runs, the window shows the app's own page (`ui/`):

| CraftBot is | The app |
|---|---|
| not installed | offers **Install CraftBot**: the setup window's pipeline (`launcher/core`), then `craftbot.py install` |
| stopped when the app opens | starts it (`craftbot.py start --no-open-browser`) |
| stopped when the app opens at login | waits: CraftBot's own login item starts it; if not, the app does once its window opens |
| stopped later (tray, terminal) | offers **Start CraftBot**; a stop someone asked for is not undone |
| starting | waits for `.agent-ready` |
| running | shows its UI |

State comes from the files run.py writes (`craftbot.pid`, `.agent-ready`,
`ui.json`), polled once a second, whoever started CraftBot: this app, a
terminal or the login item.

Closing the window hides it; the agent keeps working (schedules, proactive
tasks). The tray has Open, Open in Browser, Start, Stop, Restart, Open at
Login, Open Log and Quit. **Quit** closes the app, not CraftBot. A second
launch brings the existing window forward.

**Open at Login** (off until turned on) starts the app at sign-in, in the
tray (`--hidden`, `src/login.rs`): a Run value `CraftBot Desktop` on Windows,
`~/.config/autostart/CraftBot Desktop.desktop` on Linux, a LaunchAgent
`dev.craftos.craftbot` on macOS. It is the app's own entry, apart from the
one CraftBot writes to start the agent at login (`CraftBot`). Uninstalling
the app removes its own entry (Tauri's uninstaller and
`packaging/windows/hooks.nsh`) and leaves the agent's alone.

On Windows the product is named **CraftBot Desktop**
(`tauri.windows.conf.json`): the installer's default folder is then
`%LOCALAPPDATA%\CraftBot Desktop`, apart from CraftBot's own data root,
`%LOCALAPPDATA%\CraftBot`, which holds settings and runtimes and which the
legacy installer's uninstall empties.

### Which CraftBot

A CraftBot is its source tree (`craftbot.py`), its interpreter and its state
root. The app takes them from, in order: `--dir`, `--python` and
`--state-root` on its command line; `desktop.json` (the last ones given on a
command line); `launcher.json` (a copy this app or the setup window
installed). `craftbot.py open` passes all three, so a source checkout is
driven exactly like an installed copy.

`craftbot.py open` (the desktop shortcut) and `craftbot.py start` open the
app instead of a browser tab once it is installed: `/Applications` or
`~/Applications` on macOS; on Windows the folder the installer recorded
(`HKCU\Software\CraftOS\CraftBot Desktop`), else `%LOCALAPPDATA%\CraftBot
Desktop`; `craftbot-desktop` on `PATH` on Linux, when there is a display.
`CRAFTBOT_DESKTOP_APP` names another executable, or `off` keeps the
browser. If the app does not start (it exits with an error within two
seconds), the browser opens as before.

### What a browser does that a bare webview does not

- Links to the web, `window.open` and pages that would take over the window
  open in the default browser; the window stays on CraftBot.
- Downloads go to the Downloads folder, numbered instead of overwriting.
- Files dropped on the window reach the page (the chat's attachments).
- Notifications: while the window is in the background, agent replies,
  questions and errors become system notifications
  (`store/socket/desktopNotifications.ts` in the UI; nothing changes in a
  browser).
- Camera, microphone and screen: WebView2 and WKWebView ask the user
  themselves. WebKitGTK has getUserMedia off and no prompt of its own; the
  app turns it on and asks with a dialog on every request
  (`src/permissions.rs`).

### What the page may do

Tauri refuses commands from remote origins unless a capability names them.
The UI's origin is granted `notification:default` and nothing else, at
runtime, once its port is known (`src/shell.rs`). It cannot call the app's
own commands, open URLs or files, or reach any other plugin. Agent Apps, on
other origins, get nothing.

## Known limits

- Dictation in the chat box uses the Web Speech API, which WebKitGTK and
  WebView2 do not provide (Firefox does not either). The button says so.
- On Linux the app needs WebKitGTK 4.1, GTK 3 and libayatana-appindicator
  (the `.deb` and `.rpm` declare them; the AppImage carries them). Servers
  without a desktop keep using the setup window's `--headless` mode or
  `craftbot.py`.

## Files

Under the user data root (`launcher/core/src/paths.rs`): `desktop.json`
(see above) and `launcher.log`, shared with the setup window. The webview's
own data (local storage, cookies) is in the platform's app data folder under
`dev.craftos.craftbot`.

## Building

```bash
cd desktop
cargo test
cargo build --release                     # target/release/craftbot-desktop
npx @tauri-apps/cli@2.12.6 build          # plus installers in target/release/bundle/
```

Linux needs `libwebkit2gtk-4.1-dev libayatana-appindicator3-dev librsvg2-dev`
(Debian and Ubuntu names; on Arch `webkit2gtk-4.1 libappindicator-gtk3`).
The CraftBot version the app installs is baked in as for the setup window:
`CRAFTBOT_VERSION`, else a `VERSION` file, else "latest".

`.github/workflows/desktop-check.yml` lints and tests the app on Linux for
pull requests that change it or `launcher/core`. It builds no installers.
`.github/workflows/desktop.yml` runs only on a `v*` tag: it tests and builds
the app on every platform, signs the installers when the Release workflow's
signing secrets exist, and attaches them to the release.

### Debug builds

Two variables help exercise the app with nobody at the screen. Neither
exists in a release build.

- `CRAFTBOT_DESKTOP_EVAL_FILE=<file.js>` runs the script on every page the
  window finishes loading.
- `CRAFTBOT_DESKTOP_SNAPSHOT_DIR=<dir>` (Linux) saves what the webview shows
  every 3 seconds as `snap-NNN.ppm`. WebKit renders these itself, so they
  work on a locked screen.

## Layout

```
desktop/
  Cargo.toml, build.rs, tauri.conf.json (tauri.windows.conf.json: Windows name)
  capabilities/page.json   what the app's own page may call
  ui/                      the app's page: install, start, errors
  icons/                   generated from craftbot_logo_1.png (tauri icon)
  packaging/macos/         Info.plist usage strings, entitlements
  packaging/windows/       uninstaller hooks: login entries
  src/main.rs              plugins, window, tray, poll thread
  src/agent.rs             CraftBot's state and the jobs that change it
  src/location.rs          which CraftBot: --dir, desktop.json, launcher.json
  src/shell.rs             the window: navigation, links, downloads, capability
  src/permissions.rs       camera, microphone and screen requests
  src/tray.rs              the tray menu
  src/login.rs             Open at Login
  src/setup.rs             commands for the app's page
```
