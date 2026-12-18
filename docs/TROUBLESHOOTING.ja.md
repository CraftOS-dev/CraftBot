# 🔧 トラブルシューティングとよくある問題

**まずログを確認してください。** `python craftbot.py logs` で直近 50 行を表示できます(さらに見るには `logs -n 200`)。`install` や `start` が失敗した場合は、ログの末尾を表示してエラーで終了します。`python craftbot.py doctor` は何も変更せずに各インストール手順を確認します。インストーラーでは **Open log** をクリックします。

**インストールは何度実行しても安全です。** `python craftbot.py install` は成功済みの手順を飛ばし、残りだけを再試行します。インストーラーでは **Repair** をクリックします。

### ポート 7925 または 7926 が使用中

CraftBot は次に空いているポートに切り替え、開くべきアドレスを表示します。ポートを自分で指定するには次のようにします。

```bash
python craftbot.py start --frontend-port 8925 --backend-port 8926
```

### プロキシや社内ネットワーク

すべてのダウンロード(Python、pip、npm、Node.js)は標準のプロキシ環境変数を使います。インストールの前に、同じターミナルで設定してください。

```bash
# macOS と Linux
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

TLS 通信を検査するネットワークでも追加の設定は不要です。CraftBot は OS の証明書ストアにある証明書を信頼します。

### ダウンロードが遅い、またはつながらない(中国本土など)

インストールの前に、ダウンロード先をミラーに向けてください。

| 変数 | 用途 | 例 |
|---|---|---|
| `PIP_INDEX_URL` | Python パッケージ | `https://pypi.tuna.tsinghua.edu.cn/simple` |
| `npm_config_registry` | npm パッケージ | `https://registry.npmmirror.com` |
| `HF_ENDPOINT` | 埋め込みモデル | `https://hf-mirror.com` |
| `CRAFTBOT_MIRRORS` | Python、Node.js、PocketBase、埋め込みモデルのダウンロード | 下記参照 |

`CRAFTBOT_MIRRORS` は、`prefix=replacement`(プレフィックス=置き換え先)形式の URL 書き換えルールをセミコロンで区切って並べたものです。

```bash
export CRAFTBOT_MIRRORS="https://github.com/=https://<your-github-proxy>/https://github.com/;https://nodejs.org/dist/=https://npmmirror.com/mirrors/node/"
```

Python パッケージとメモリ用の埋め込みモデルは、ミラーを使っても固定された SHA-256 チェックサムで検証されるため、ミラーがそれらを変えることはできません。Python と Node.js のランタイムはチェックサムが固定されていないため、信頼できるミラーだけを使ってください。Windows PowerShell では `export` の代わりに `$env:NAME = "value"` で変数を設定します。

### デスクトップのないサーバー

サーバーでソースからインストールし、ブラウザは開かないようにします。

```bash
python3 craftbot.py install --no-open-browser
```

CraftBot は `localhost` で待ち受け、`localhost` 宛てのブラウザ接続だけを受け付けます。自分のコンピューターから使うには、両方のポートを同じ番号で転送する SSH トンネルを作成し、自分のコンピューターで http://localhost:7925 を開きます。

```bash
ssh -L 7925:localhost:7925 -L 7926:localhost:7926 user@server
```

`CRAFTBOT_BIND_HOST` を設定すると、CraftBot は別のネットワークインターフェースで待ち受けます(Docker イメージでは `0.0.0.0`)。リモートからのアクセスには、引き続き SSH トンネルを使ってください。

### Linux: 再起動後に CraftBot が起動しない

自動起動は systemd のユーザーサービスなので、systemd のユーザーセッションが必要です。ログインしなくても起動時に CraftBot を開始し、ログアウト後も動かし続けるには、次のコマンドを一度実行します。

```bash
loginctl enable-linger $USER
```

systemd がない環境(systemd を有効にしていない WSL など)では、起動のたびに `python3 craftbot.py start` を実行してください。

### macOS: インストーラーがブロックされる

インストーラーはまだコード署名されていません。macOS 15 以降では、一度開こうとした後に **システム設定 > プライバシーとセキュリティ** を開き、**このまま開く**(Open Anyway)をクリックします。macOS 12 から 14 では、アプリを右クリックして **開く**(Open)を選びます。

### Windows: SmartScreen がインストーラーをブロックする

**詳細情報**(More info)をクリックし、**実行**(Run anyway)をクリックします。この警告は、インストーラーがまだコード署名されていないために表示されます。

### Windows: `python` を実行すると Microsoft Store が開く

Python がインストールされていません。インストーラーを使うか、[python.org](https://www.python.org/downloads/) から Python をインストールして `py craftbot.py install` を実行してください。

### CraftBot のデータを別の場所に置く

インストールの前に `CRAFTBOT_HOME` にフォルダーを指定すると、CraftBot のデータとダウンロードしたランタイムがすべてそこに保存されます(容量の大きいドライブなど)。自動起動でもこの設定が引き継がれます。

### ブラウザ機能(Playwright)

Mini Browser とブラウザ自動化は Playwright の Chromium を使います。このダウンロードに失敗しても、CraftBot のほかの機能はそのまま使えます。後で `python craftbot.py install` をもう一度実行すると再試行します。
