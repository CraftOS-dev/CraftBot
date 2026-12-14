# 🔧 故障排查与常见问题

**先查看日志。** `python craftbot.py logs` 显示最近 50 行日志(更多:`logs -n 200`)。`install` 或 `start` 失败时,会打印日志末尾并以错误状态退出。`python craftbot.py doctor` 会逐项检查安装步骤,不做任何改动。在安装程序中可点击 **Open log**。

**重新运行安装是安全的。** `python craftbot.py install` 会跳过已成功的步骤,只重试其余步骤。在安装程序中可点击 **Repair**。

### 7925 或 7926 端口被占用

CraftBot 会改用下一个空闲端口,并打印需要打开的地址。如需自行指定端口:

```bash
python craftbot.py start --frontend-port 8925 --backend-port 8926
```

### 代理或公司网络

所有下载(Python、pip、npm、Node.js)都会使用标准代理环境变量。请在安装前于同一个终端中设置:

```bash
# macOS 和 Linux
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

对 TLS 流量进行检查的网络无需额外设置:CraftBot 信任操作系统证书库中的证书。

### 下载缓慢或无法访问(例如在中国大陆)

安装前将下载指向镜像:

| 变量 | 用途 | 示例 |
|---|---|---|
| `PIP_INDEX_URL` | Python 包 | `https://pypi.tuna.tsinghua.edu.cn/simple` |
| `npm_config_registry` | npm 包 | `https://registry.npmmirror.com` |
| `HF_ENDPOINT` | 嵌入模型 | `https://hf-mirror.com` |
| `CRAFTBOT_MIRRORS` | Python、Node.js、PocketBase 和嵌入模型的下载 | 见下文 |

`CRAFTBOT_MIRRORS` 是以分号分隔的 `prefix=replacement`(前缀=替换地址)URL 改写规则:

```bash
export CRAFTBOT_MIRRORS="https://github.com/=https://<your-github-proxy>/https://github.com/;https://nodejs.org/dist/=https://npmmirror.com/mirrors/node/"
```

Python 依赖包和记忆嵌入模型仍会按固定的 SHA-256 校验值进行校验,因此镜像无法改变它们。Python 和 Node.js 运行时没有固定校验值,请只为它们使用你信任的镜像。在 Windows PowerShell 中,请用 `$env:NAME = "value"` 代替 `export` 设置变量。

### 没有桌面环境的服务器

在服务器上从源码安装,并且不打开浏览器:

```bash
python3 craftbot.py install --no-open-browser
```

CraftBot 只监听 `localhost`,并且只接受以 `localhost` 访问的浏览器连接。要从自己的电脑访问,请建立一个以相同端口号转发两个端口的 SSH 隧道,然后在自己的电脑上打开 http://localhost:7925:

```bash
ssh -L 7925:localhost:7925 -L 7926:localhost:7926 user@server
```

`CRAFTBOT_BIND_HOST` 可以让 CraftBot 监听其他网络接口(Docker 镜像使用 `0.0.0.0`)。远程访问仍应通过 SSH 隧道进行。

### Linux:重启后 CraftBot 没有自动启动

自启动是一个 systemd 用户服务,因此需要 systemd 用户会话。如需在开机时无需登录即可启动 CraftBot,并在注销后继续运行,请执行一次:

```bash
loginctl enable-linger $USER
```

在没有 systemd 的环境中(例如未启用 systemd 的 WSL),请在每次开机后运行 `python3 craftbot.py start`。

### macOS:安装程序被拦截

安装程序尚未进行代码签名。在 macOS 15 及更高版本上,先尝试打开一次,然后打开 **系统设置 > 隐私与安全性** 并点击 **仍要打开**(Open Anyway)。在 macOS 12 至 14 上,右键点击该应用并选择 **打开**(Open)。

### Windows:SmartScreen 拦截安装程序

点击 **更多信息**(More info),再点击 **仍要运行**(Run anyway)。出现该提示是因为安装程序尚未进行代码签名。

### Windows:输入 `python` 后打开了 Microsoft Store

说明系统中没有安装 Python。请使用安装程序,或从 [python.org](https://www.python.org/downloads/) 安装 Python 后运行 `py craftbot.py install`。

### 将 CraftBot 的数据存放在其他位置

安装前将 `CRAFTBOT_HOME` 设置为某个文件夹(例如容量更大的磁盘上的文件夹),CraftBot 的全部数据和下载的运行时都会存放在那里。自启动会保留该设置。

### 浏览器功能(Playwright)

Mini Browser 和浏览器自动化使用 Playwright 的 Chromium。即使它下载失败,CraftBot 的其余功能仍可正常使用。之后重新运行 `python craftbot.py install` 即可重试。
