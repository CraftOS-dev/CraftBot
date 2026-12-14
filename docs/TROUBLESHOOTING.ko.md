# 🔧 문제 해결 및 자주 발생하는 이슈

**먼저 로그를 확인하세요.** `python craftbot.py logs`는 최근 50줄을 보여 줍니다(더 보려면 `logs -n 200`). `install` 또는 `start`가 실패하면 로그의 마지막 부분을 출력하고 오류로 종료합니다. `python craftbot.py doctor`는 아무것도 변경하지 않고 각 설치 단계를 점검합니다. 설치 프로그램에서는 **Open log**를 클릭합니다.

**설치는 다시 실행해도 안전합니다.** `python craftbot.py install`은 이미 성공한 단계를 건너뛰고 나머지만 다시 시도합니다. 설치 프로그램에서는 **Repair**를 클릭합니다.

### 7925 또는 7926 포트가 이미 사용 중일 때

CraftBot은 다음 빈 포트로 옮기고 열어야 할 주소를 출력합니다. 포트를 직접 지정하려면 다음과 같이 실행합니다.

```bash
python craftbot.py start --frontend-port 8925 --backend-port 8926
```

### 프록시 또는 회사 네트워크

모든 다운로드(Python, pip, npm, Node.js)는 표준 프록시 환경 변수를 사용합니다. 설치하기 전에 같은 터미널에서 설정하세요.

```bash
# macOS 및 Linux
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

TLS 트래픽을 검사하는 네트워크에서도 추가 설정이 필요 없습니다. CraftBot은 운영 체제 인증서 저장소의 인증서를 신뢰합니다.

### 다운로드가 느리거나 막힐 때(예: 중국 본토)

설치하기 전에 다운로드 주소를 미러로 지정하세요.

| 변수 | 용도 | 예시 |
|---|---|---|
| `PIP_INDEX_URL` | Python 패키지 | `https://pypi.tuna.tsinghua.edu.cn/simple` |
| `npm_config_registry` | npm 패키지 | `https://registry.npmmirror.com` |
| `HF_ENDPOINT` | 임베딩 모델 | `https://hf-mirror.com` |
| `CRAFTBOT_MIRRORS` | Python, Node.js, PocketBase, 임베딩 모델 다운로드 | 아래 참고 |

`CRAFTBOT_MIRRORS`는 `prefix=replacement`(접두사=대체 주소) 형식의 URL 재작성 규칙을 세미콜론으로 구분한 목록입니다.

```bash
export CRAFTBOT_MIRRORS="https://github.com/=https://<your-github-proxy>/https://github.com/;https://nodejs.org/dist/=https://npmmirror.com/mirrors/node/"
```

Python 패키지와 메모리 임베딩 모델은 미러를 거쳐도 고정된 SHA-256 체크섬으로 검증되므로, 미러가 이를 바꿀 수 없습니다. Python과 Node.js 런타임은 체크섬이 고정되어 있지 않으므로, 신뢰할 수 있는 미러만 사용하세요. Windows PowerShell에서는 `export` 대신 `$env:NAME = "value"`로 변수를 설정합니다.

### 데스크톱이 없는 서버

서버에서 브라우저를 열지 않고 소스로 설치합니다.

```bash
python3 craftbot.py install --no-open-browser
```

CraftBot은 `localhost`에서만 수신하며, `localhost`로 접속한 브라우저 연결만 받습니다. 내 컴퓨터에서 사용하려면 두 포트를 같은 번호로 전달하는 SSH 터널을 연 다음, 내 컴퓨터에서 http://localhost:7925를 엽니다.

```bash
ssh -L 7925:localhost:7925 -L 7926:localhost:7926 user@server
```

`CRAFTBOT_BIND_HOST`를 설정하면 CraftBot이 다른 네트워크 인터페이스에서 수신합니다(Docker 이미지는 `0.0.0.0` 사용). 원격 접속에는 여전히 SSH 터널을 사용하세요.

### Linux: 재부팅 후 CraftBot이 시작되지 않을 때

자동 시작은 systemd 사용자 서비스이므로 systemd 사용자 세션이 필요합니다. 로그인하지 않아도 부팅 시 CraftBot이 시작되고 로그아웃 후에도 계속 실행되게 하려면 다음 명령을 한 번 실행합니다.

```bash
loginctl enable-linger $USER
```

systemd가 없는 환경(예: systemd를 켜지 않은 WSL)에서는 부팅할 때마다 `python3 craftbot.py start`를 실행하세요.

### macOS: 설치 프로그램이 차단될 때

설치 프로그램은 아직 코드 서명이 되어 있지 않습니다. macOS 15 이상에서는 한 번 열기를 시도한 뒤 **시스템 설정 > 개인정보 보호 및 보안**을 열고 **그래도 열기**(Open Anyway)를 클릭합니다. macOS 12부터 14까지는 앱을 마우스 오른쪽 버튼으로 클릭하고 **열기**(Open)를 선택합니다.

### Windows: SmartScreen이 설치 프로그램을 차단할 때

**추가 정보**(More info)를 클릭한 다음 **실행**(Run anyway)을 클릭합니다. 이 경고는 설치 프로그램이 아직 코드 서명되지 않았기 때문에 표시됩니다.

### Windows: `python`을 입력하면 Microsoft Store가 열릴 때

Python이 설치되어 있지 않다는 뜻입니다. 설치 프로그램을 사용하거나, [python.org](https://www.python.org/downloads/)에서 Python을 설치한 뒤 `py craftbot.py install`을 실행하세요.

### CraftBot 데이터를 다른 위치에 두기

설치하기 전에 `CRAFTBOT_HOME`을 폴더로 지정하면 CraftBot의 모든 데이터와 내려받은 런타임이 그 폴더(예: 용량이 큰 드라이브)에 저장됩니다. 자동 시작도 이 설정을 유지합니다.

### 브라우저 기능(Playwright)

Mini Browser와 브라우저 자동화는 Playwright의 Chromium을 사용합니다. 이 다운로드가 실패해도 CraftBot의 나머지 기능은 정상적으로 동작합니다. 나중에 `python craftbot.py install`을 다시 실행하면 재시도합니다.
