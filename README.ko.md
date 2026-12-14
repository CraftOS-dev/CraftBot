<div align="center">
    <img src="assets/README_cover.png" alt="CraftBot" width="1280"/>
</div>

대부분의 에이전트 하네스는 채팅과 도구 호출에서 멈춥니다. CraftBot은 거기서 한 발 더 나아갑니다. 자신만의 SaaS 도구를 직접 만들고, 진화시키고, 운영하며, 그 도구 계층을 통해 사용자와 소통하고 자동화를 수행합니다.

그 외에도 CraftBot은 범용 에이전트 하네스의 핵심 기능을 모두 갖추고 있습니다. 원격 직원처럼 작업을 수행하고, 사용자의 선호와 목표를 기억하며, 사용자에게 중요한 일을 주도적으로 계획하고 실행하도록 돕습니다.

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
  <a href="README.md">English</a> | <a href="README.ja.md">日本語</a> | <a href="README.cn.md">简体中文</a> | <a href="README.zh-TW.md">繁體中文</a> | <a href="README.es.md">Español</a> | <a href="README.pt-BR.md">Português</a> | <a href="README.fr.md">Français</a> | <a href="README.de.md">Deutsch</a>
</p>

**npm으로 설치**

```bash
npm install -g craftbot
craftbot
```

**또는 데스크톱 앱 다운로드**

<p align="center">
  <a href="https://github.com/CraftOS-dev/CraftBot/releases/latest/download/CraftBot-windows-setup.exe"><img src="https://img.shields.io/badge/%EB%8B%A4%EC%9A%B4%EB%A1%9C%EB%93%9C-Windows-0078D4?style=for-the-badge&logo=data:image/svg%2bxml;base64,PHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmciIHZpZXdCb3g9IjAgMCAyNCAyNCI+PHBhdGggZmlsbD0iI2ZmZiIgZD0iTTAgMy40NSA5LjgyIDIuMXY5LjQ3SDB6bTExLjAzLTEuNTJMMjQgMHYxMS40NUgxMS4wM3pNMCAxMi41NWg5LjgydjkuNDhMMCAyMC42OHptMTEuMDMuMTNIMjRWMjRsLTEyLjk3LTEuODN6Ii8+PC9zdmc+" alt="Windows용 다운로드"></a>
  <a href="https://github.com/CraftOS-dev/CraftBot/releases/latest/download/CraftBot-macos.dmg"><img src="https://img.shields.io/badge/%EB%8B%A4%EC%9A%B4%EB%A1%9C%EB%93%9C-macOS-000000?style=for-the-badge&logo=apple&logoColor=white" alt="macOS용 다운로드"></a>
  <a href="https://github.com/CraftOS-dev/CraftBot/releases/latest/download/CraftBot-linux-x86_64.AppImage"><img src="https://img.shields.io/badge/%EB%8B%A4%EC%9A%B4%EB%A1%9C%EB%93%9C-Linux-FCC624?style=for-the-badge&logo=linux&logoColor=black" alt="Linux용 다운로드"></a>
</p>

<p align="center">Linux ARM64, .deb·.rpm 패키지, 설치 프로그램 등 다른 방법은 <a href="#-설치">설치</a>를 참고하세요.</p>

## ✨ 주요 기능

자체 SaaS 도구를 만들고 운영할 수 있는 AI 에이전트라는 점 외에도, CraftBot은 에이전트 하네스로서의 핵심 기능을 모두 갖추고 있어 작업, 도구, 메모리, 일상 워크플로 전반에서 범용 AI 에이전트로 사용자와 함께 일할 수 있습니다.

- **에이전트 프로필** 40개 이상의 에이전트 프로필(CEO 에이전트, 재무 에이전트, 마케팅 리드 에이전트, DevOps 엔지니어, 영상 프로듀서 에이전트 등 37종)이 당신을 위해 일할 준비가 되어 있습니다. **[CraftBot Agent Bundles](https://github.com/CraftOS-dev/craftbot-agent-bundles)** 에서 원하는 역할을 찾아 원클릭으로 가져올 수 있습니다.
- **플레이북 카탈로그** AI 에이전트로 무엇을 자동화해야 할지 모르시겠나요? CraftBot에는 120개의 플레이북(19개 카테고리에 걸쳐)이 바로 사용할 수 있도록 준비되어 있습니다. 상단 바에서 플레이북 선택기를 열고 플레이북을 고르면, 바로 작업을 실행해 줍니다.
- **Agent App.** CraftBot 안에서 동작하는 커스텀 앱을 만들고, 가져오고, 발전시킬 수 있습니다. 에이전트는 UI의 상태를 항상 인지하고 있으며, 그 데이터를 직접 읽고 쓰고 다룰 수 있습니다.
- **멀티태스킹과 세션 라우팅.** 아직도 `/new` 명령어를 직접 입력하시나요? CraftBot은 언제 새 세션을 시작하고 언제 기존 작업을 이어갈지 스스로 판단하여 대화와 컨텍스트를 하나로 유지합니다.
- **셀프 호스팅 & BYOK.** OpenAI, Google Gemini, Anthropic Claude, OpenRouter 등을 지원하는 유연한 LLM 제공자 시스템. 또는 Ollama로 토큰 소비 0으로 자신만의 모델을 호스팅할 수 있습니다.
- **메모리 시스템.** CraftBot과의 상호작용으로부터 구축되는 세컨드 브레인입니다. 하이브리드 방식: RAG + 지식 그래프 + 에이전트 파일 시스템. CraftBot은 자정에 "꿈을 꾸며" 하루 동안 일어난 이벤트를 통합합니다.
- **능동적 에이전트.** 당신의 선호, 습관, 인생 목표를 학습합니다. 그리고 계획을 세우고 작업을 시작(물론 승인을 받아)하여 당신이 인생에서 더 나아질 수 있도록 돕습니다.
- **외부 도구 통합.** Google Workspace, Slack, Notion, Zoom, LinkedIn, Discord, Telegram 등 당신의 앱(더 많이 추가될 예정!)과 OAuth 또는 자체 키로 연결할 수 있습니다. 각 통합에 여러 계정을 연결할 수 있습니다.
- **Skills와 MCP.** 150개 이상의 MCP와 170개 이상의 Skills가 준비되어 있습니다. 새로운 Skills와 MCP를 빠르게 설치할 수 있고, 완료된 작업에서 한 번의 클릭으로 Skills를 만들거나 개선할 수 있습니다.
- **브라우저 또는 터미널.** 당신에게 맞는 방식으로 CraftBot을 사용하세요. 일상적인 사용에는 간단한 브라우저 UI를, 또는 같은 채팅·설정·Agent App을 그대로 쓰는 터미널 에디션(`python run.py --tui`)을 사용할 수 있습니다.

---


## 🌱 Agent App

**Agent App는 사용자의 필요에 맞춰 함께 진화하는 시스템/앱/대시보드입니다.**

<div align="center">
    <img src="assets/agent_app_banner.gif" alt="CraftBot Banner" width="1280"/>
</div>

- AI 코파일럿이 내장된 칸반 보드가 필요한가요?
- 당신의 워크플로에 딱 맞춘 커스텀 CRM은요?
- CraftBot이 대신 읽고 조작할 수 있는 회사 대시보드는요?

CraftBot과 나란히 실행되고, 필요가 변할수록 함께 성장하는 Agent App로 띄워 보세요.

### Agent App를 만드는 세 가지 방법

1. **처음부터 빌드.** 자연어로 원하는 것을 설명하세요. CraftBot이
   데이터 모델, 백엔드 API, React UI를 골조로 잡고, 구조화된
   설계 프로세스를 통해 함께 다듬어 갑니다.

<div align="center">
    <img src="assets/agent-app-custom-build.png" alt="Building a Agent App from scratch" width="448"/>
</div>

2. **마켓플레이스에서 설치.** [living-ui-marketplace](https://github.com/CraftOS-dev/living-ui-marketplace)에서 커뮤니티가 만든 Agent App를 둘러보세요.

<div align="center">
    <img src="assets/living-ui-marketplace.png" alt="Agent App marketplace" width="448"/>
</div>

3. **기존 프로젝트 가져오기.** Go, Node.js, Python, Rust 소스 코드나
   정적 사이트, GitHub 저장소를 CraftBot에 알려주세요. 런타임을 감지하고 헬스 체크를 설정한 뒤 Agent App로 감싸줍니다.

<div align="center">
    <img src="assets/agent-app-import.png" alt="Importing an existing project as a Agent App" width="448"/>
</div>

### CraftBot을 루프 안에 두고 계속 진화

Agent App는 "완성"이라는 게 없습니다. 필요가 바뀌면 에이전트에게 기능을
추가하거나, 화면을 다시 디자인하거나, 새로운 데이터를 연결하도록 요청하세요.

CraftBot은 모든 Agent App에 내장되어 있으며 그 **상태를 항상 인지**합니다.
현재 DOM과 폼 값을 읽고, REST API로 앱 데이터를 조회하며,
사용자를 대신해 액션을 트리거할 수 있습니다.

### SaaS 도구를 열린 상태로, 살아 있는 채로

자기 자신만의 Agent App를 만들고, 커스터마이즈하고, 진화시키며, 결코 당신의 필요에 완벽히 맞춰지지 않은 구독형 도구에 대한 의존을 줄여보세요.

---
 
# 5분 안에 체험해 볼 수 있는 Agent App 3종
 
- **📋 칸반 보드**: 모든 작업, 후속 조치, CTA를 한 곳에. CraftBot이 직접 운영하며 PM 업무를 대신 처리할 수 있습니다.
- **📊 습관 트래커**: 습관을 만들고 추적하세요. GitHub 스타일의 활동 캘린더로 개발자처럼 습관을 관리할 수 있습니다.
- **🐦 Luolinglo**: 듀오링고는 아니지만, 새로운 언어를 배우고 플래시카드를 만들며 CraftBot과 함께 연습할 수 있습니다.

**[Agent App 마켓플레이스 둘러보고 기여하기 →](https://craftos.net/marketplace)**

---

## 🧰 설치

**요구 사항**

- Windows 10 또는 11(x64), macOS 12 이상(Apple Silicon 또는 Intel), 또는 Linux(x86_64 또는 ARM64)
- 5 GB 이상의 여유 디스크 공간
- LLM 제공업체(OpenAI, Anthropic, Google Gemini, OpenRouter 등)의 API 키, 또는 Ollama로 실행하는 로컬 모델
- npm 설치에만 필요: Node.js 18.17 이상(`craftbot` 명령을 실행할 때만 사용)
- 소스 설치에만 필요: Python 3.8 이상. Node.js는 필요하지 않습니다.

### 방법 1: npm(권장)

```bash
npm install -g craftbot
craftbot
```

처음 실행하면 CraftBot을 설치하고 시작한 뒤 엽니다. 데스크톱 앱이 설치되어 있으면 앱에서, 없으면 브라우저에서 열립니다. 그다음부터는 `craftbot`만 실행하면 다시 열 수 있습니다. 명령을 설치하지 않고 한 번만 실행하려면 `npx craftbot`을 사용하세요.

CraftBot은 자체 Python과 Node.js를 사용하므로 시스템에 설치된 버전은 건드리지 않습니다. 현재 사용자 계정에만 설치되며 관리자 권한이 필요하지 않습니다.

```bash
craftbot                                            # 필요하면 설치한 뒤 시작하고 열기
craftbot uninstall                                  # CraftBot 제거(데이터와 설정은 유지)
npm install -g craftbot@latest && craftbot update   # CraftBot을 최신 릴리스로 업데이트
```

### 방법 2: 데스크톱 앱

CraftBot을 전용 창에서 쓸 수 있는 앱으로, 트레이 아이콘도 제공합니다. 처음 열 때 CraftBot을 설치하고, 실행 중이 아니면 시작하며, 창을 닫아도 백그라운드에서 계속 실행합니다.

| 시스템 | 다운로드 |
|---|---|
| Windows 10 또는 11(x64) | [CraftBot-windows-setup.exe](https://github.com/CraftOS-dev/CraftBot/releases/latest/download/CraftBot-windows-setup.exe) |
| macOS 12 이상(Apple Silicon 및 Intel) | [CraftBot-macos.dmg](https://github.com/CraftOS-dev/CraftBot/releases/latest/download/CraftBot-macos.dmg) |
| Linux(x86_64) | [AppImage](https://github.com/CraftOS-dev/CraftBot/releases/latest/download/CraftBot-linux-x86_64.AppImage) · [.deb](https://github.com/CraftOS-dev/CraftBot/releases/latest/download/CraftBot-linux-x86_64.deb) · [.rpm](https://github.com/CraftOS-dev/CraftBot/releases/latest/download/CraftBot-linux-x86_64.rpm) |
| Linux(ARM64) | [AppImage](https://github.com/CraftOS-dev/CraftBot/releases/latest/download/CraftBot-linux-aarch64.AppImage) · [.deb](https://github.com/CraftOS-dev/CraftBot/releases/latest/download/CraftBot-linux-aarch64.deb) · [.rpm](https://github.com/CraftOS-dev/CraftBot/releases/latest/download/CraftBot-linux-aarch64.rpm) |

Windows SmartScreen이나 macOS가 처음 실행을 막는다면 [문제 해결](docs/TROUBLESHOOTING.ko.md)을 참고하세요.

### 방법 3: 설치 프로그램(Python과 Git 불필요)

[최신 릴리스](https://github.com/CraftOS-dev/CraftBot/releases/latest)에서 사용 중인 시스템에 맞는 파일을 내려받으세요.

| 시스템 | 파일 |
|---|---|
| Windows(x64) | `CraftBotInstaller-windows.exe` |
| macOS(Apple Silicon 및 Intel) | `CraftBotInstaller-macos.zip` |
| Linux(x86_64) | `CraftBotInstaller-linux-x86_64` |
| Linux(ARM64) | `CraftBotInstaller-linux-aarch64` |

파일을 열고 **Install CraftBot**을 클릭합니다. 설치 프로그램이 CraftBot에 필요한 모든 것을 내려받고, CraftBot을 시작한 뒤 브라우저에서 엽니다.

설치 프로그램은 아직 코드 서명이 되어 있지 않아 처음 실행할 때 한 단계가 더 필요합니다.

- **Windows:** SmartScreen에 "Windows의 PC 보호" 메시지가 표시되면 **추가 정보**(More info)를 클릭한 다음 **실행**(Run anyway)을 클릭합니다.
- **macOS:** 파일의 압축을 풀고 `CraftBotInstaller.app`을 엽니다. macOS 15 이상에서는 처음 실행이 차단됩니다. **시스템 설정 > 개인정보 보호 및 보안**을 열고 CraftBotInstaller 관련 메시지 옆의 **그래도 열기**(Open Anyway)를 클릭한 뒤 확인합니다. macOS 12부터 14까지는 앱을 마우스 오른쪽 버튼으로 클릭하고 **열기**(Open)를 선택합니다.
- **Linux:** 파일에 실행 권한을 주고 데스크톱 세션에서 실행합니다(데스크톱이 없는 서버에서는 소스 설치를 사용하세요).
  ```bash
  chmod +x CraftBotInstaller-linux-x86_64
  ./CraftBotInstaller-linux-x86_64
  ```

### 방법 4: 소스에서 설치

컴퓨터에 이미 있는 Python 3.8 이상이면 어떤 버전이든 됩니다. CraftBot은 전용 Python 3.10과 Node.js 24를 직접 내려받으며, 시스템에 설치된 Python이나 Node.js는 변경하지 않습니다.

```bash
git clone --depth 1 https://github.com/CraftOS-dev/CraftBot.git
cd CraftBot
```

그다음 사용 중인 시스템에 맞는 설치 명령을 실행합니다.

```bash
# Windows
python craftbot.py install        # 또는: py craftbot.py install

# macOS 및 Linux
python3 craftbot.py install
```

- **Git이 없나요?** [저장소 페이지](https://github.com/CraftOS-dev/CraftBot)에서 **Code > Download ZIP**을 클릭하고, 압축을 푼 폴더에서 터미널을 열어 같은 명령을 실행하세요.
- **Python이 없거나 3.8보다 오래된 버전인가요?** npm(방법 1), 데스크톱 앱(방법 2) 또는 설치 프로그램(방법 3)을 사용하세요.

첫 설치에서는 약 1 GB를 내려받으며, 일반적인 네트워크에서 몇 분 정도 걸립니다. 완료되면 CraftBot이 백그라운드에서 실행되고, 브라우저에서 http://localhost:7925를 열며, 데스크톱 바로가기를 만듭니다. 7925 또는 7926 포트가 이미 사용 중이면 CraftBot은 다음 빈 포트를 사용하고 열어야 할 주소를 출력합니다.

처음 시작할 때 브라우저 온보딩에서 LLM API 키를 입력합니다. CraftBot은 키를 `app/config/settings.json`에 저장하며(나중에 설정에서 변경 가능), `.env` 파일에서 API 키를 읽지 않습니다.

### CraftBot 관리

설치할 때와 같은 `python` 또는 `python3` 명령을 사용합니다.

```bash
python craftbot.py start      # 백그라운드에서 CraftBot 시작
python craftbot.py stop       # CraftBot 중지
python craftbot.py restart    # CraftBot 재시작
python craftbot.py status     # 실행 여부와 자동 시작 등록 여부 확인
python craftbot.py logs       # 최근 50줄의 로그 표시(더 보려면 logs -n 200)
python craftbot.py uninstall  # 중지, 자동 시작 해제, 패키지 제거
python run.py --tui           # 브라우저 대신 터미널에서 실행
```

npm으로 설치했다면 대신 `craftbot <명령>` 형식으로 실행하세요. 예: `craftbot stop`, `craftbot tui`.

설치 프로그램을 사용하는 경우 설치 프로그램 창에서 같은 작업을 할 수 있습니다(**Start**, **Stop**, **Repair**, **Uninstall**).

> [!TIP]
> `install` 또는 `start` 이후에는 **CraftBot 데스크톱 바로가기**가 자동으로 생성됩니다. 브라우저를 닫았다면 바로가기를 더블 클릭하여 다시 열 수 있습니다.

문제가 있나요? [문제 해결 및 자주 발생하는 이슈](docs/TROUBLESHOOTING.ko.md)를 참고하세요.

---

## 🐳 컨테이너로 실행

Docker 이미지는 필요한 모든 것이 미리 설치된 상태로 CraftBot을 브라우저 모드로 실행합니다. Python 3.10과 고정된 의존성, Node.js 24, 브라우저 UI, PocketBase, Playwright의 Chromium이 포함되어 있습니다.

저장소 루트에서 다음을 실행합니다.

```bash
docker compose up -d
```

첫 빌드에는 몇 분이 걸립니다. 그다음 http://localhost:7925를 열고 온보딩에서 LLM API 키를 입력합니다.

설정과 API 키, 에이전트 파일, 메모리, 로그는 `craftbot-data` 볼륨에 저장되므로 컨테이너를 다시 시작하거나 이미지를 다시 빌드해도 유지됩니다.

```bash
docker compose logs -f craftbot              # 로그 실시간 보기
docker compose ps                            # 헬스 체크를 포함한 상태 확인
docker compose down                          # 중지(데이터 볼륨은 유지됨)
git pull && docker compose up -d --build     # 최신 버전으로 업데이트
```

- CraftBot UI에는 자체 로그인 기능이 없으므로 포트는 `127.0.0.1`에만 공개됩니다. 원격 서버에서도 이 설정을 유지하고, [문제 해결](docs/TROUBLESHOOTING.ko.md#데스크톱이-없는-서버) 문서에서 설명한 SSH 터널로 접속하세요. 호스트 포트는 7925와 7926으로 유지하세요. CraftBot은 이 포트로 `localhost`를 통해 접속한 브라우저 연결만 받습니다.
- 셸 또는 `docker-compose.yml`과 같은 폴더의 `.env` 파일에 설정한 프록시 및 미러 변수(`HTTPS_PROXY`, `PIP_INDEX_URL`, `HF_ENDPOINT`, `CRAFTBOT_MIRRORS`, 그리고 `.env.example`에 나열된 기타 변수)는 컨테이너로 전달됩니다.
- Agent App은 컨테이너 안의 3100~3199 포트에서 실행되며, 아직 호스트 브라우저에서 열 수 없습니다. Agent App을 사용하려면 설치 프로그램이나 소스 설치를 사용하세요.
- Compose 없이 실행하려면:
  ```bash
  docker build -t craftbot .
  docker run -d --name craftbot -p 127.0.0.1:7925:7925 -p 127.0.0.1:7926:7926 --shm-size 1g -v craftbot-data:/data craftbot
  ```

---

## 🤝 기여 방법

PR 환영합니다! 워크플로(fork → `dev`에서 브랜치 → PR)는 [CONTRIBUTING.md](CONTRIBUTING.md)를 참고하세요. 모든 PR은 자동으로 lint + 스모크 테스트 CI를 통과해야 합니다. 

> [!IMPORTANT]
> **CraftBot**은 매주 개선이 이루어지는, 활발히 개발 중인 프로젝트입니다. 질문이 있거나 더 빠른 대화를 원한다면 [Discord](https://discord.gg/ZN9YHc37HG)에 참여하시거나, thamyikfoong(at)craftos.net 로 이메일을 보내주세요.

---

## 🧾 라이선스

이 프로젝트는 [MIT 라이선스](LICENSE) 하에 배포됩니다. 자유롭게 사용, 호스팅, 수익화할 수 있습니다 (배포 및 수익화 시에는 본 프로젝트에 대한 출처 표기가 필요합니다).

---

## ⭐ 감사의 말

[CraftOS](https://craftos.net/)와 기여자들이 함께 개발하고 유지보수합니다.  
**CraftBot**이 도움이 되었다면 저장소에 ⭐를 눌러주시고 주변에 공유해 주세요!

---

## Star 히스토리

<a href="https://star-history.dera.page/#CraftOS-dev/CraftBot&type=date&legend=top-left">
 <picture>
   <source media="(prefers-color-scheme: dark)" srcset="https://star-history.dera.page/svg?repos=CraftOS-dev/CraftBot&type=date&theme=dark&legend=top-left" />
   <source media="(prefers-color-scheme: light)" srcset="https://star-history.dera.page/svg?repos=CraftOS-dev/CraftBot&type=date&legend=top-left" />
   <img alt="Star History Chart" src="https://star-history.dera.page/svg?repos=CraftOS-dev/CraftBot&type=date&legend=top-left" />
 </picture>
</a>
