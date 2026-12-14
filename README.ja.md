<div align="center">
    <img src="assets/README_cover.png" alt="CraftBot" width="1280"/>
</div>

ほとんどのエージェントハーネスは、チャットとツール呼び出しで止まります。CraftBotはその先へ進みます。自分自身のSaaSツールを構築し、進化させ、運用し、そのツールレイヤーを通じてあなたとコミュニケーションし、自動化を行います。

それに加えて、CraftBotは汎用エージェントハーネスとしてのコア機能をすべて備えています。リモート従業員のようにタスクを実行し、あなたの好みや目標を記憶し、あなたにとって大切なことを能動的に計画・実行する手助けをします。

<p align="center">
  <img src="https://img.shields.io/badge/OS-Windows-blue?logo=windows&logoColor=white" alt="Windows">
  <img src="https://img.shields.io/badge/OS-macOS-lightgrey?logo=apple&logoColor=white" alt="macOS">
  <img src="https://img.shields.io/badge/OS-Linux-yellow?logo=linux&logoColor=black" alt="Linux">


  <a href="https://github.com/CraftOS-dev/CraftBot">
    <img src="https://img.shields.io/github/stars/CraftOS-dev/CraftBot?style=social" alt="GitHub Repo stars">
  </a>

  <img src="https://img.shields.io/github/license/CraftOS-dev/CraftBot" alt="License">

  <a href="https://discord.gg/ZN9YHc37HG">
    <img src="https://img.shields.io/badge/Discord-Join%20the%20community-5865F2?logo=discord&logoColor=white" alt="Discord">
  </a>

  <a href="https://deepwiki.com/CraftOS-dev/CraftBot">
    <img src="https://img.shields.io/badge/Ask-DeepWiki-1F6FEB" alt="Ask DeepWiki">
  </a>
</p>

<div align="center">
	
[![SPONSORED BY E2B FOR STARTUPS](https://img.shields.io/badge/SPONSORED%20BY-E2B%20FOR%20STARTUPS-ff8800?style=for-the-badge)](https://e2b.dev/startups)
</div>

<p align="center">
  <a href="README.md">English</a> | <a href="README.cn.md">简体中文</a> | <a href="README.zh-TW.md">繁體中文</a> | <a href="README.ko.md">한국어</a> | <a href="README.es.md">Español</a> | <a href="README.pt-BR.md">Português</a> | <a href="README.fr.md">Français</a> | <a href="README.de.md">Deutsch</a>
</p>

**npm でインストール**

```bash
npm install -g craftbot
craftbot
```

**またはデスクトップアプリをダウンロード**

<p align="center">
  <a href="https://github.com/CraftOS-dev/CraftBot/releases/latest/download/CraftBot-windows-setup.exe"><img src="https://img.shields.io/badge/%E3%83%80%E3%82%A6%E3%83%B3%E3%83%AD%E3%83%BC%E3%83%89-Windows-0078D4?style=for-the-badge&logo=data:image/svg%2bxml;base64,PHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmciIHZpZXdCb3g9IjAgMCAyNCAyNCI+PHBhdGggZmlsbD0iI2ZmZiIgZD0iTTAgMy40NSA5LjgyIDIuMXY5LjQ3SDB6bTExLjAzLTEuNTJMMjQgMHYxMS40NUgxMS4wM3pNMCAxMi41NWg5LjgydjkuNDhMMCAyMC42OHptMTEuMDMuMTNIMjRWMjRsLTEyLjk3LTEuODN6Ii8+PC9zdmc+" alt="Windows 版をダウンロード"></a>
  <a href="https://github.com/CraftOS-dev/CraftBot/releases/latest/download/CraftBot-macos.dmg"><img src="https://img.shields.io/badge/%E3%83%80%E3%82%A6%E3%83%B3%E3%83%AD%E3%83%BC%E3%83%89-macOS-000000?style=for-the-badge&logo=apple&logoColor=white" alt="macOS 版をダウンロード"></a>
  <a href="https://github.com/CraftOS-dev/CraftBot/releases/latest/download/CraftBot-linux-x86_64.AppImage"><img src="https://img.shields.io/badge/%E3%83%80%E3%82%A6%E3%83%B3%E3%83%AD%E3%83%BC%E3%83%89-Linux-FCC624?style=for-the-badge&logo=linux&logoColor=black" alt="Linux 版をダウンロード"></a>
</p>

<p align="center">Linux(ARM64)版、.deb・.rpm パッケージ、インストーラーなどは <a href="#-インストール">インストール</a> をご覧ください。</p>

## ✨ 主な特徴

自前のSaaSツールを作って動かせるAIエージェントというだけでなく、CraftBotはエージェントハーネスのコア機能をひと通り備えており、あなたのタスク・ツール・記憶・日々のワークフローと一緒に動く汎用AIエージェントとして機能します。

- **エージェントプロファイル** 40以上のエージェントプロファイル(CEOエージェント、財務エージェント、マーケティングリードエージェント、DevOpsエンジニア、動画プロデューサーエージェントなど37種類)があなたのために働く準備が整っています。**[CraftBot Agent Bundles](https://github.com/CraftOS-dev/craftbot-agent-bundles)** から欲しいロールを見つけ、ワンクリックでインポートできます。
- **プレイブックカタログ** AIエージェントで何を自動化すればよいかわからない?CraftBotには120のプレイブック(19カテゴリーにまたがる)がすぐに使える状態で用意されています。上部バーからプレイブックピッカーを開き、プレイブックを選ぶと、すぐにタスクを実行してくれます。
- **Agent App.** CraftBotの中で動くカスタムアプリを構築・インポート・進化させられます。エージェントはUIの状態を常に把握し、そのデータを直接読み書き・操作できます。
- **マルチタスクとセッションルーティング.** まだ`/new`コマンドを叩いていますか？CraftBotは、いつ新しいセッションを始め、いつ既存のタスクを再開すべきかを自分で判断し、会話とコンテキストを一本化します。
- **セルフホスト & BYOK.** OpenAI、Google Gemini、Anthropic Claude、OpenRouterなどに対応する柔軟なLLMプロバイダーシステム。Ollamaを使えば、自分のモデルをトークン消費ゼロでホストすることも可能です。
- **メモリーシステム.** CraftBotとのやり取りから構築されるセカンドブレイン。ハイブリッド構成:RAG + ナレッジグラフ + エージェントファイルシステム。CraftBotは深夜に「夢を見て」、その日の出来事を統合します。
- **能動的なエージェント.** あなたの好み、習慣、人生の目標を学習。そのうえで計画を立て、タスクを起動(もちろん承認付きで)し、あなたの人生をより良くする手助けをします。
- **外部ツールとの連携.** Google Workspace、Slack、Notion、Zoom、LinkedIn、Discord、Telegramなどのアプリと接続可能(今後さらに追加予定)。OAuthまたは自分のキーでの利用に対応しています。各連携には複数のアカウントを接続できます。
- **スキル & MCP.** 150以上のMCPと170以上のスキルが利用可能。新しいスキルやMCPもすぐに導入できます。完了したタスクからワンクリックでスキルを作成・改善することもできます。
- **ブラウザでもターミナルでも.** あなたの使い方に合わせて選べます。日常使いには手軽なブラウザUIを、またはチャット・設定・Agent Appをそのまま使える本格的なターミナル版（`python run.py --tui`）をどうぞ。

---


## 🌱 Agent App

**Agent Appは、あなたのニーズに合わせて進化していくシステム/アプリ/ダッシュボードです。**

<div align="center">
    <img src="assets/agent_app_banner.gif" alt="CraftBot Banner" width="1280"/>
</div>

- AIコパイロット付きのカンバンボードが欲しい?
- 自分のワークフローにぴったり合うカスタムCRMは?
- CraftBotがあなたに代わって読み取り・操作できる社内ダッシュボードは?

Agent Appとして立ち上げれば、CraftBotと並んで動作し、あなたのニーズの変化に合わせて成長します。

### Agent Appを作る3つの方法

1. **ゼロから構築.** 欲しいものを自然な言葉で説明してください。CraftBotが
   データモデル、バックエンドAPI、ReactのUIを足場として組み上げ、
   構造化された設計プロセスを通して一緒に改善していきます。

<div align="center">
    <img src="assets/agent-app-custom-build.png" alt="Building a Agent App from scratch" width="448"/>
</div>

2. **マーケットプレイスからインストール.** コミュニティが作ったAgent Appを[living-ui-marketplace](https://github.com/CraftOS-dev/living-ui-marketplace)から探せます。

<div align="center">
    <img src="assets/living-ui-marketplace.png" alt="Agent App marketplace" width="448"/>
</div>

3. **既存プロジェクトをインポート.** Go、Node.js、Python、Rust、
   または静的なソースコードやGitHubリポジトリをCraftBotに渡してください。ランタイムを検出し、ヘルスチェックを設定し、Agent Appとしてラップします。

<div align="center">
    <img src="assets/agent-app-import.png" alt="Importing an existing project as a Agent App" width="448"/>
</div>

### CraftBotを内部に組み込んだまま進化し続ける

Agent Appに「完成」はありません。ニーズが変われば、機能を追加したり、
ビューをリデザインしたり、新しいデータと連携させたり、エージェントに頼んでください。

CraftBotはすべてのAgent Appに組み込まれており、**状態を常に把握**しています。
現在のDOMやフォーム値を読み取り、REST API経由で
アプリのデータを参照し、あなたに代わってアクションを起こせます。

### SaaSツールをオープンに、生き続けるものへ

自分専用のAgent Appを構築・カスタマイズ・進化させ、自分の用途に完璧には合わないサブスクリプションツールへの依存を減らしていきましょう。

---
 
# 5分で試せる3つのAgent App
 
- **📋 カンバンボード**: タスク、フォローアップ、CTAをすべて一か所に。CraftBotが操作してPM業務を肩代わりできます。
- **📊 習慣トラッカー**: 習慣を作り、追跡する。開発者がコミットを刻むように、GitHub風のアクティビティカレンダーで習慣を可視化。
- **🐦 Luolinglo**: Duolingoではないですが、新しい言語を学び、フラッシュカードを作り、CraftBotと一緒に練習できます。

**[Agent Appマーケットプレイスを見る・投稿する →](https://craftos.net/marketplace)**

---

## 🧰 インストール

**必要条件**

- Windows 10 または 11(x64)、macOS 12 以降(Apple Silicon または Intel)、または Linux(x86_64 または ARM64)
- 5 GB 以上の空きディスク容量
- LLM プロバイダー(OpenAI、Anthropic、Google Gemini、OpenRouter など)の API キー、または Ollama で動かすローカルモデル
- npm でインストールする場合のみ: Node.js 18.17 以降(`craftbot` コマンドの実行にだけ使います)
- ソースからインストールする場合のみ: Python 3.8 以降。Node.js は不要です。

### 方法 1: npm(推奨)

```bash
npm install -g craftbot
craftbot
```

初回の実行で CraftBot をインストールして起動し、デスクトップアプリがあればアプリで、なければブラウザで開きます。2 回目以降も `craftbot` を実行するだけで開けます。コマンドをインストールせずに一度だけ使うなら `npx craftbot` を実行してください。

CraftBot は専用の Python と Node.js を自分で用意するので、システムにインストールされているものには手を加えません。インストールはユーザー単位で、管理者権限は不要です。

```bash
craftbot                                            # 必要ならインストールし、起動して開く
craftbot uninstall                                  # CraftBot を削除(データと設定は残ります)
npm install -g craftbot@latest && craftbot update   # CraftBot を最新リリースに更新
```

### 方法 2: デスクトップアプリ

CraftBot を専用のウィンドウで使えるアプリで、トレイアイコンも備えています。初めて開いたときに CraftBot をインストールし、止まっていれば起動し、ウィンドウを閉じてもバックグラウンドで動かし続けます。

| システム | ダウンロード |
|---|---|
| Windows 10 または 11(x64) | [CraftBot-windows-setup.exe](https://github.com/CraftOS-dev/CraftBot/releases/latest/download/CraftBot-windows-setup.exe) |
| macOS 12 以降(Apple Silicon と Intel) | [CraftBot-macos.dmg](https://github.com/CraftOS-dev/CraftBot/releases/latest/download/CraftBot-macos.dmg) |
| Linux(x86_64) | [AppImage](https://github.com/CraftOS-dev/CraftBot/releases/latest/download/CraftBot-linux-x86_64.AppImage) · [.deb](https://github.com/CraftOS-dev/CraftBot/releases/latest/download/CraftBot-linux-x86_64.deb) · [.rpm](https://github.com/CraftOS-dev/CraftBot/releases/latest/download/CraftBot-linux-x86_64.rpm) |
| Linux(ARM64) | [AppImage](https://github.com/CraftOS-dev/CraftBot/releases/latest/download/CraftBot-linux-aarch64.AppImage) · [.deb](https://github.com/CraftOS-dev/CraftBot/releases/latest/download/CraftBot-linux-aarch64.deb) · [.rpm](https://github.com/CraftOS-dev/CraftBot/releases/latest/download/CraftBot-linux-aarch64.rpm) |

Windows の SmartScreen や macOS に初回の起動をブロックされた場合は、[トラブルシューティング](docs/TROUBLESHOOTING.ja.md)をご覧ください。

### 方法 3: インストーラー(Python や Git は不要)

[最新リリース](https://github.com/CraftOS-dev/CraftBot/releases/latest)から、お使いのシステム用のファイルをダウンロードしてください。

| システム | ファイル |
|---|---|
| Windows(x64) | `CraftBotInstaller-windows.exe` |
| macOS(Apple Silicon と Intel) | `CraftBotInstaller-macos.zip` |
| Linux(x86_64) | `CraftBotInstaller-linux-x86_64` |
| Linux(ARM64) | `CraftBotInstaller-linux-aarch64` |

ファイルを開いて **Install CraftBot** をクリックします。インストーラーが CraftBot に必要なものをすべてダウンロードし、CraftBot を起動してブラウザで開きます。

インストーラーはまだコード署名されていないため、初回の起動時に次の操作が 1 つ必要です。

- **Windows:** SmartScreen に「Windows によって PC が保護されました」と表示されたら、**詳細情報**(More info)をクリックし、**実行**(Run anyway)をクリックします。
- **macOS:** ファイルを解凍して `CraftBotInstaller.app` を開きます。macOS 15 以降では最初の起動がブロックされます。**システム設定 > プライバシーとセキュリティ** を開き、CraftBotInstaller に関するメッセージの横にある **このまま開く**(Open Anyway)をクリックして確認します。macOS 12 から 14 では、アプリを右クリックして **開く**(Open)を選びます。
- **Linux:** ファイルに実行権限を付け、デスクトップセッションから実行します(デスクトップのないサーバーではソースからインストールしてください)。
  ```bash
  chmod +x CraftBotInstaller-linux-x86_64
  ./CraftBotInstaller-linux-x86_64
  ```

### 方法 4: ソースからインストール

コンピューターにすでにある Python 3.8 以降であれば、どのバージョンでも使えます。CraftBot は専用の Python 3.10 と Node.js 24 を自分でダウンロードし、システムにインストールされている Python や Node.js は変更しません。

```bash
git clone --depth 1 https://github.com/CraftOS-dev/CraftBot.git
cd CraftBot
```

続いて、お使いのシステムに合わせてインストールコマンドを実行します。

```bash
# Windows
python craftbot.py install        # または: py craftbot.py install

# macOS と Linux
python3 craftbot.py install
```

- **Git がない場合:** [リポジトリのページ](https://github.com/CraftOS-dev/CraftBot)で **Code > Download ZIP** をクリックし、解凍したフォルダーでターミナルを開いて同じコマンドを実行します。
- **Python がない、または 3.8 より古い場合:** npm(方法 1)、デスクトップアプリ(方法 2)、またはインストーラー(方法 3)を使ってください。

初回のインストールでは約 1 GB をダウンロードするため、一般的な回線で数分かかります。完了すると CraftBot はバックグラウンドで動作し、ブラウザで http://localhost:7925 を開き、デスクトップショートカットを作成します。ポート 7925 または 7926 が使用中の場合は、次に空いているポートを使い、開くべきアドレスを表示します。

初回起動時には、ブラウザのオンボーディングで LLM の API キーを入力します。キーは `app/config/settings.json` に保存され(後から設定画面で変更できます)、CraftBot が `.env` ファイルから API キーを読み込むことはありません。

### CraftBot の管理

インストール時と同じ `python` または `python3` コマンドを使います。

```bash
python craftbot.py start      # CraftBot をバックグラウンドで起動
python craftbot.py stop       # CraftBot を停止
python craftbot.py restart    # CraftBot を再起動
python craftbot.py status     # 稼働状況と自動起動の有無を確認
python craftbot.py logs       # 直近 50 行のログを表示(さらに見るには logs -n 200)
python craftbot.py uninstall  # 停止し、自動起動を解除し、パッケージをアンインストール
python run.py --tui           # ブラウザではなくターミナルで実行
```

npm でインストールした場合は、代わりに `craftbot <コマンド>` を使います(例: `craftbot stop`、`craftbot tui`)。

インストーラーを使っている場合は、インストーラーのウィンドウから同じ操作ができます(**Start**、**Stop**、**Repair**、**Uninstall**)。

> [!TIP]
> `install`や`start`の後には、**CraftBotのデスクトップショートカット**が自動で作成されます。ブラウザを閉じてしまった場合は、このショートカットをダブルクリックすると再び開けます。

うまくいかない場合は、[トラブルシューティングとよくある問題](docs/TROUBLESHOOTING.ja.md)をご覧ください。

---

## 🐳 コンテナで実行する

Docker イメージは、必要なものがすべてプリインストールされた状態で CraftBot をブラウザモードで実行します。内容は Python 3.10 とロックされた依存関係、Node.js 24、ブラウザ UI、PocketBase、Playwright の Chromium です。

リポジトリのルートで次を実行します。

```bash
docker compose up -d
```

初回のビルドには数分かかります。その後 http://localhost:7925 を開き、オンボーディングで LLM の API キーを入力します。

設定と API キー、エージェントのファイル、メモリー、ログは `craftbot-data` ボリュームに保存されるため、コンテナの再起動やイメージの再ビルド後も残ります。

```bash
docker compose logs -f craftbot              # ログを追跡表示
docker compose ps                            # ヘルスチェックを含む状態を確認
docker compose down                          # 停止(データボリュームは残ります)
git pull && docker compose up -d --build     # 最新バージョンに更新
```

- CraftBot の UI には独自のログイン機能がないため、ポートは `127.0.0.1` にのみ公開されます。リモートサーバーでもこの設定のままにし、[トラブルシューティング](docs/TROUBLESHOOTING.ja.md#デスクトップのないサーバー)で説明している SSH トンネルで接続してください。ホスト側のポートは 7925 と 7926 のままにしてください。CraftBot は、これらのポートへの `localhost` 宛てのブラウザ接続だけを受け付けます。
- シェル、または `docker-compose.yml` と同じフォルダーの `.env` ファイルで設定したプロキシとミラーの変数(`HTTPS_PROXY`、`PIP_INDEX_URL`、`HF_ENDPOINT`、`CRAFTBOT_MIRRORS` と、`.env.example` に記載のその他の変数)は、コンテナに渡されます。
- Agent App はコンテナ内のポート 3100 から 3199 で動作し、現時点ではホストのブラウザから開けません。Agent App を使う場合は、インストーラーまたはソースからのインストールを使ってください。
- Compose を使わない場合:
  ```bash
  docker build -t craftbot .
  docker run -d --name craftbot -p 127.0.0.1:7925:7925 -p 127.0.0.1:7926:7926 --shm-size 1g -v craftbot-data:/data craftbot
  ```

---

## 🤝 コントリビュート方法

PR歓迎です! ワークフロー(フォーク → `dev`からブランチを切る → PR)については[CONTRIBUTING.md](CONTRIBUTING.md)をご覧ください。すべてのプルリクエストはリント + スモークテストCIを自動で通過します。

> [!IMPORTANT]
> **CraftBot**は毎週改善が入る、活発に開発中のプロジェクトです。質問や素早いやり取りがしたい場合は、[Discord](https://discord.gg/ZN9YHc37HG)に参加するか、thamyikfoong(at)craftos.net までメールしてください。

---

## 🧾 ライセンス

このプロジェクトは [MITライセンス](LICENSE) の下で公開されています。自由に利用・ホスト・収益化していただけます(配布や収益化を行う場合は、本プロジェクトのクレジット表記が必要です)。

---

## ⭐ 謝辞

[CraftOS](https://craftos.net/) とコントリビューターによって開発・メンテナンスされています。  
**CraftBot** が役に立ったら、ぜひリポジトリに⭐を付けて、他の人にもシェアしてください!

---

## スター履歴

<a href="https://star-history.dera.page/#CraftOS-dev/CraftBot&type=date&legend=top-left">
 <picture>
   <source media="(prefers-color-scheme: dark)" srcset="https://star-history.dera.page/svg?repos=CraftOS-dev/CraftBot&type=date&theme=dark&legend=top-left" />
   <source media="(prefers-color-scheme: light)" srcset="https://star-history.dera.page/svg?repos=CraftOS-dev/CraftBot&type=date&legend=top-left" />
   <img alt="Star History Chart" src="https://star-history.dera.page/svg?repos=CraftOS-dev/CraftBot&type=date&legend=top-left" />
 </picture>
</a>
