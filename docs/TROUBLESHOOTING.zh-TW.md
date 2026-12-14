# 🔧 疑難排解與常見問題

**先查看記錄。** `python craftbot.py logs` 會顯示最近 50 行記錄(更多:`logs -n 200`)。`install` 或 `start` 失敗時,會顯示記錄的最後幾行並以錯誤狀態結束。`python craftbot.py doctor` 會逐一檢查每個安裝步驟,不做任何變更。在安裝程式中可點選 **Open log**。

**重新執行安裝是安全的。** `python craftbot.py install` 會略過已經成功的步驟,只重試其餘步驟。在安裝程式中可點選 **Repair**。

### 7925 或 7926 連接埠已被占用

CraftBot 會改用下一個可用的連接埠,並顯示要開啟的網址。若要自行指定連接埠:

```bash
python craftbot.py start --frontend-port 8925 --backend-port 8926
```

### Proxy 或公司網路

所有下載(Python、pip、npm、Node.js)都會使用標準的 Proxy 環境變數。請在安裝前於同一個終端機中設定:

```bash
# macOS 與 Linux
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

會檢查 TLS 流量的網路不需要額外設定:CraftBot 會信任作業系統憑證存放區中的憑證。

### 下載緩慢或無法連線(例如在中國大陸)

安裝前將下載來源指向鏡像站:

| 變數 | 用途 | 範例 |
|---|---|---|
| `PIP_INDEX_URL` | Python 套件 | `https://pypi.tuna.tsinghua.edu.cn/simple` |
| `npm_config_registry` | npm 套件 | `https://registry.npmmirror.com` |
| `HF_ENDPOINT` | 嵌入模型 | `https://hf-mirror.com` |
| `CRAFTBOT_MIRRORS` | Python、Node.js、PocketBase 與嵌入模型的下載 | 見下方 |

`CRAFTBOT_MIRRORS` 是以分號分隔的 `prefix=replacement`(前綴=替換網址)URL 改寫規則:

```bash
export CRAFTBOT_MIRRORS="https://github.com/=https://<your-github-proxy>/https://github.com/;https://nodejs.org/dist/=https://npmmirror.com/mirrors/node/"
```

Python 套件和記憶嵌入模型仍會以固定的 SHA-256 檢查碼驗證,因此鏡像站無法改變它們。Python 和 Node.js 執行環境沒有固定檢查碼,請只為它們使用你信任的鏡像站。在 Windows PowerShell 中,請用 `$env:NAME = "value"` 取代 `export` 來設定變數。

### 沒有桌面環境的伺服器

在伺服器上從原始碼安裝,且不開啟瀏覽器:

```bash
python3 craftbot.py install --no-open-browser
```

CraftBot 只監聽 `localhost`,並且只接受以 `localhost` 連線的瀏覽器。若要從自己的電腦使用,請建立以相同連接埠號碼轉送兩個連接埠的 SSH 通道,然後在自己的電腦上開啟 http://localhost:7925:

```bash
ssh -L 7925:localhost:7925 -L 7926:localhost:7926 user@server
```

`CRAFTBOT_BIND_HOST` 可讓 CraftBot 監聽其他網路介面(Docker 映像檔使用 `0.0.0.0`)。遠端存取仍應透過 SSH 通道進行。

### Linux:重新開機後 CraftBot 沒有自動啟動

自動啟動是一個 systemd 使用者服務,因此需要 systemd 使用者工作階段。若要在開機時不需登入即可啟動 CraftBot,並在登出後繼續執行,請執行一次:

```bash
loginctl enable-linger $USER
```

在沒有 systemd 的環境中(例如未啟用 systemd 的 WSL),請在每次開機後執行 `python3 craftbot.py start`。

### macOS:安裝程式被阻擋

安裝程式尚未進行程式碼簽署。在 macOS 15 或更新版本上,先嘗試開啟一次,然後開啟 **系統設定 > 隱私權與安全性** 並點選 **強制打開**(Open Anyway)。在 macOS 12 至 14 上,請在 App 上按右鍵並選擇 **打開**(Open)。

### Windows:SmartScreen 阻擋安裝程式

點選 **其他資訊**(More info),再點選 **仍要執行**(Run anyway)。出現這個警告是因為安裝程式尚未進行程式碼簽署。

### Windows:輸入 `python` 卻開啟了 Microsoft Store

表示系統中沒有安裝 Python。請使用安裝程式,或從 [python.org](https://www.python.org/downloads/) 安裝 Python 後執行 `py craftbot.py install`。

### 將 CraftBot 的資料存放在其他位置

安裝前將 `CRAFTBOT_HOME` 設為某個資料夾(例如容量較大的磁碟上的資料夾),CraftBot 的所有資料與下載的執行環境都會存放在那裡。自動啟動會保留這項設定。

### 瀏覽器功能(Playwright)

Mini Browser 與瀏覽器自動化使用 Playwright 的 Chromium。即使它下載失敗,CraftBot 的其他功能仍可正常使用。之後重新執行 `python craftbot.py install` 即可重試。
