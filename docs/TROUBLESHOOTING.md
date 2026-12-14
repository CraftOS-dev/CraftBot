# 🔧 Troubleshooting & Common Issues

**Start with the log.** `python craftbot.py logs` shows the last 50 lines (`logs -n 200` for more). When `install` or `start` fails, it prints the end of the log and exits with an error. `python craftbot.py doctor` checks every install step without changing anything. In the installer, click **Open log**.

**Re-running the install is safe.** `python craftbot.py install` skips the steps that already succeeded and retries the rest. In the installer, click **Repair**.

### Ports 7925 or 7926 are already in use

CraftBot moves to the next free ports and prints the address to open. To choose the ports yourself:

```bash
python craftbot.py start --frontend-port 8925 --backend-port 8926
```

### Proxy or corporate network

Every download (Python, pip, npm, Node.js) uses the standard proxy variables. Set them in the same terminal before you install:

```bash
# macOS and Linux
export HTTPS_PROXY=http://proxy.example.com:8080
export HTTP_PROXY=http://proxy.example.com:8080
export NO_PROXY=localhost,127.0.0.1
python3 craftbot.py install
```

```powershell
# Windows PowerShell
$env:HTTPS_PROXY = "http://proxy.example.com:8080"
$env:HTTP_PROXY = "http://proxy.example.com:8080"
$env:NO_PROXY = "localhost,127.0.0.1"
python craftbot.py install
```

Networks that inspect TLS traffic need no extra step: CraftBot trusts the certificates in your operating system's certificate store.

### Slow or blocked downloads (for example in mainland China)

Point the downloads at mirrors before you install:

| Variable | Used for | Example |
|---|---|---|
| `PIP_INDEX_URL` | Python packages | `https://pypi.tuna.tsinghua.edu.cn/simple` |
| `npm_config_registry` | npm packages | `https://registry.npmmirror.com` |
| `HF_ENDPOINT` | Embedding model | `https://hf-mirror.com` |
| `CRAFTBOT_MIRRORS` | Python, Node.js, PocketBase and embedding model downloads | see below |

`CRAFTBOT_MIRRORS` is a semicolon-separated list of `prefix=replacement` URL rewrites:

```bash
export CRAFTBOT_MIRRORS="https://github.com/=https://<your-github-proxy>/https://github.com/;https://nodejs.org/dist/=https://npmmirror.com/mirrors/node/"
```

Python packages and the memory embedding model are still checked against pinned SHA-256 checksums, so a mirror cannot change them. The Python and Node.js runtimes are not pinned, so only use a mirror you trust for those. In Windows PowerShell, set variables with `$env:NAME = "value"` instead of `export`.

### Server without a desktop

Install from source on the server without opening a browser:

```bash
python3 craftbot.py install --no-open-browser
```

CraftBot listens on `localhost` and only accepts browser connections addressed to `localhost`. To use it from your own computer, open an SSH tunnel that forwards both ports with the same numbers, then open http://localhost:7925 on your computer:

```bash
ssh -L 7925:localhost:7925 -L 7926:localhost:7926 user@server
```

`CRAFTBOT_BIND_HOST` makes CraftBot listen on another interface (the Docker image uses `0.0.0.0`). For remote access, the SSH tunnel is still the supported way in.

### Linux: CraftBot does not start after a reboot

Auto-start is a systemd user service, so it needs a systemd user session. To start CraftBot at boot without logging in, and to keep it running after you log out, enable lingering once:

```bash
loginctl enable-linger $USER
```

Without systemd (for example WSL with systemd disabled), run `python3 craftbot.py start` after each boot.

### macOS: the installer is blocked

The installer is not code-signed yet. On macOS 15 or later, try to open it once, then open **System Settings > Privacy & Security** and click **Open Anyway**. On macOS 12 to 14, right-click the app and choose **Open**.

### Windows: SmartScreen blocks the installer

Click **More info**, then **Run anyway**. The warning appears because the installer is not code-signed yet.

### Windows: `python` opens the Microsoft Store

Python is not installed. Use the installer, or install Python from [python.org](https://www.python.org/downloads/) and run `py craftbot.py install`.

### Keeping CraftBot's data somewhere else

Set `CRAFTBOT_HOME` to a folder before you install to keep all CraftBot data and downloaded runtimes there, for example on a larger drive. Auto-start keeps the setting.

### Browser features (Playwright)

The Mini Browser and browser automation use Playwright's Chromium. If its download fails, the rest of CraftBot still works. Re-run `python craftbot.py install` later to retry.
