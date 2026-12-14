# 🔧 Fehlerbehebung & häufige Probleme

**Beginne mit dem Log.** `python craftbot.py logs` zeigt die letzten 50 Zeilen (mehr mit `logs -n 200`). Schlägt `install` oder `start` fehl, gibt der Befehl das Ende des Logs aus und beendet sich mit einem Fehler. `python craftbot.py doctor` prüft jeden Installationsschritt, ohne etwas zu verändern. Im Installer klickst du auf **Open log**.

**Die Installation erneut auszuführen ist sicher.** `python craftbot.py install` überspringt bereits erfolgreiche Schritte und wiederholt nur den Rest. Im Installer klickst du auf **Repair**.

### Port 7925 oder 7926 ist belegt

CraftBot weicht auf die nächsten freien Ports aus und gibt die Adresse aus, die du öffnen musst. So legst du die Ports selbst fest:

```bash
python craftbot.py start --frontend-port 8925 --backend-port 8926
```

### Proxy oder Firmennetzwerk

Alle Downloads (Python, pip, npm, Node.js) verwenden die üblichen Proxy-Variablen. Setze sie vor der Installation im selben Terminal:

```bash
# macOS und Linux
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

Netzwerke, die TLS-Verkehr prüfen, brauchen keinen zusätzlichen Schritt: CraftBot vertraut den Zertifikaten im Zertifikatsspeicher deines Betriebssystems.

### Langsame oder blockierte Downloads (zum Beispiel in Festlandchina)

Leite die Downloads vor der Installation auf Mirrors um:

| Variable | Wofür | Beispiel |
|---|---|---|
| `PIP_INDEX_URL` | Python-Pakete | `https://pypi.tuna.tsinghua.edu.cn/simple` |
| `npm_config_registry` | npm-Pakete | `https://registry.npmmirror.com` |
| `HF_ENDPOINT` | Embedding-Modell | `https://hf-mirror.com` |
| `CRAFTBOT_MIRRORS` | Downloads von Python, Node.js, PocketBase und Embedding-Modell | siehe unten |

`CRAFTBOT_MIRRORS` ist eine durch Semikolons getrennte Liste von URL-Umschreibungen im Format `prefix=replacement` (Präfix=Ersatz):

```bash
export CRAFTBOT_MIRRORS="https://github.com/=https://<your-github-proxy>/https://github.com/;https://nodejs.org/dist/=https://npmmirror.com/mirrors/node/"
```

Python-Pakete und das Embedding-Modell für den Speicher werden weiterhin gegen fest hinterlegte SHA-256-Prüfsummen geprüft, ein Mirror kann sie also nicht verändern. Die Python- und Node.js-Laufzeiten sind nicht fest hinterlegt, verwende dafür nur einen Mirror, dem du vertraust. In Windows PowerShell setzt du Variablen mit `$env:NAME = "value"` statt `export`.

### Server ohne Desktop

Installiere CraftBot auf dem Server aus dem Quellcode, ohne einen Browser zu öffnen:

```bash
python3 craftbot.py install --no-open-browser
```

CraftBot lauscht auf `localhost` und nimmt nur Browserverbindungen an, die an `localhost` gerichtet sind. Um CraftBot von deinem eigenen Rechner aus zu nutzen, öffne einen SSH-Tunnel, der beide Ports mit denselben Nummern weiterleitet, und öffne dann http://localhost:7925 auf deinem Rechner:

```bash
ssh -L 7925:localhost:7925 -L 7926:localhost:7926 user@server
```

`CRAFTBOT_BIND_HOST` lässt CraftBot auf einer anderen Netzwerkschnittstelle lauschen (das Docker-Image verwendet `0.0.0.0`). Für den Fernzugriff bleibt der SSH-Tunnel der vorgesehene Weg.

### Linux: CraftBot startet nach einem Neustart nicht

Der Autostart ist ein systemd-Benutzerdienst und braucht daher eine systemd-Benutzersitzung. Damit CraftBot beim Booten ohne Anmeldung startet und nach dem Abmelden weiterläuft, aktiviere einmalig Lingering:

```bash
loginctl enable-linger $USER
```

Ohne systemd (zum Beispiel unter WSL ohne aktiviertes systemd) startest du CraftBot nach jedem Booten mit `python3 craftbot.py start`.

### macOS: Der Installer wird blockiert

Der Installer ist noch nicht codesigniert. Ab macOS 15 versuchst du einmal, ihn zu öffnen, öffnest dann **Systemeinstellungen > Datenschutz & Sicherheit** und klickst auf **Dennoch öffnen** (Open Anyway). Unter macOS 12 bis 14 klickst du mit der rechten Maustaste auf die App und wählst **Öffnen** (Open).

### Windows: SmartScreen blockiert den Installer

Klicke auf **Weitere Informationen** (More info) und dann auf **Trotzdem ausführen** (Run anyway). Die Warnung erscheint, weil der Installer noch nicht codesigniert ist.

### Windows: `python` öffnet den Microsoft Store

Python ist nicht installiert. Nutze den Installer oder installiere Python von [python.org](https://www.python.org/downloads/) und führe `py craftbot.py install` aus.

### CraftBot-Daten an einem anderen Ort speichern

Setze vor der Installation `CRAFTBOT_HOME` auf einen Ordner, damit alle CraftBot-Daten und heruntergeladenen Laufzeitumgebungen dort liegen, zum Beispiel auf einem größeren Laufwerk. Der Autostart übernimmt diese Einstellung.

### Browser-Funktionen (Playwright)

Der Mini Browser und die Browser-Automatisierung verwenden Playwrights Chromium. Schlägt dieser Download fehl, funktioniert der Rest von CraftBot trotzdem. Führe später `python craftbot.py install` erneut aus, um es nochmals zu versuchen.
