# craftbot

Install and run [CraftBot](https://github.com/CraftOS-dev/CraftBot), the AI
agent that builds and runs its own tools.

```bash
npx craftbot
```

The first run installs CraftBot, then starts it and opens it: in the
CraftBot desktop app when that is installed, otherwise in your browser.
After that, the same command opens it again.

Node.js 18.17 or later is needed only to run this command. CraftBot brings
its own Python and Node.js and does not use yours.

## Commands

```bash
npx craftbot                 # install if needed, start, open
npx craftbot@latest update   # update CraftBot to the latest release
npx craftbot uninstall       # remove CraftBot; your data and settings stay
npx craftbot stop            # also: start, restart, status, logs, tui,
                             # doctor, autostart, repair
```

`npm install -g craftbot` gives you the `craftbot` command without `npx`.

## How it works

This package installs nothing itself. When CraftBot is missing, it downloads
the installer from the matching
[GitHub release](https://github.com/CraftOS-dev/CraftBot/releases), checks it
against the SHA-256 published with this package (`checksums.json`), and runs
it without a window. That is the same setup the downloadable installer runs.
Every other command goes to the installed CraftBot (`craftbot.py`).

CraftBot is installed per user, with no administrator rights:

| | Program | Data |
|---|---|---|
| Windows | `%LOCALAPPDATA%\Programs\CraftBot` | `%LOCALAPPDATA%\CraftBot` |
| macOS | `~/Applications/CraftBot` | `~/Library/Application Support/CraftBot` |
| Linux | `~/.local/share/craftbot/source` | `~/.local/share/craftbot` |

`CRAFTBOT_HOME` moves the data folder. A copy of CraftBot run from a source
checkout is not managed by this command.

## Troubleshooting

- Behind a proxy, Node 24 and later use `HTTPS_PROXY` when
  `NODE_USE_ENV_PROXY=1` is set.
- `CRAFTBOT_INSTALLER=/path/to/installer` uses an installer you downloaded
  yourself instead of fetching one.
- The setup log is `launcher.log` in the data folder.
