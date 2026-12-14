# 🔧 Dépannage et problèmes courants

**Commencez par le journal.** `python craftbot.py logs` affiche les 50 dernières lignes (davantage avec `logs -n 200`). Lorsque `install` ou `start` échoue, la commande affiche la fin du journal et se termine avec une erreur. `python craftbot.py doctor` vérifie chaque étape de l'installation sans rien modifier. Dans l'installateur, cliquez sur **Open log**.

**Relancer l'installation ne pose aucun risque.** `python craftbot.py install` saute les étapes déjà réussies et ne réessaie que les autres. Dans l'installateur, cliquez sur **Repair**.

### Les ports 7925 ou 7926 sont déjà utilisés

CraftBot passe aux ports libres suivants et affiche l'adresse à ouvrir. Pour choisir les ports vous-même :

```bash
python craftbot.py start --frontend-port 8925 --backend-port 8926
```

### Proxy ou réseau d'entreprise

Tous les téléchargements (Python, pip, npm, Node.js) utilisent les variables de proxy standard. Définissez-les dans le même terminal avant l'installation :

```bash
# macOS et Linux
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

Les réseaux qui inspectent le trafic TLS ne demandent aucune étape supplémentaire : CraftBot fait confiance aux certificats du magasin de certificats de votre système d'exploitation.

### Téléchargements lents ou bloqués (par exemple en Chine continentale)

Avant l'installation, redirigez les téléchargements vers des miroirs :

| Variable | Usage | Exemple |
|---|---|---|
| `PIP_INDEX_URL` | Paquets Python | `https://pypi.tuna.tsinghua.edu.cn/simple` |
| `npm_config_registry` | Paquets npm | `https://registry.npmmirror.com` |
| `HF_ENDPOINT` | Modèle d'embeddings | `https://hf-mirror.com` |
| `CRAFTBOT_MIRRORS` | Téléchargements de Python, Node.js, PocketBase et du modèle d'embeddings | voir ci-dessous |

`CRAFTBOT_MIRRORS` est une liste de réécritures d'URL au format `prefix=replacement` (préfixe=remplacement), séparées par des points-virgules :

```bash
export CRAFTBOT_MIRRORS="https://github.com/=https://<your-github-proxy>/https://github.com/;https://nodejs.org/dist/=https://npmmirror.com/mirrors/node/"
```

Les paquets Python et le modèle d'embeddings de la mémoire restent vérifiés avec des sommes de contrôle SHA-256 épinglées : un miroir ne peut donc pas les modifier. Les environnements d'exécution Python et Node.js ne sont pas épinglés, n'utilisez donc pour eux qu'un miroir de confiance. Dans Windows PowerShell, définissez les variables avec `$env:NAME = "value"` au lieu de `export`.

### Serveur sans bureau

Installez depuis les sources sur le serveur sans ouvrir de navigateur :

```bash
python3 craftbot.py install --no-open-browser
```

CraftBot écoute sur `localhost` et n'accepte que les connexions de navigateur adressées à `localhost`. Pour l'utiliser depuis votre propre ordinateur, ouvrez un tunnel SSH qui redirige les deux ports avec les mêmes numéros, puis ouvrez http://localhost:7925 sur votre ordinateur :

```bash
ssh -L 7925:localhost:7925 -L 7926:localhost:7926 user@server
```

`CRAFTBOT_BIND_HOST` fait écouter CraftBot sur une autre interface réseau (l'image Docker utilise `0.0.0.0`). Pour l'accès à distance, le tunnel SSH reste la méthode prévue.

### Linux : CraftBot ne démarre pas après un redémarrage

Le démarrage automatique est un service utilisateur systemd ; il a donc besoin d'une session utilisateur systemd. Pour que CraftBot démarre au boot sans ouverture de session et continue de tourner après la déconnexion, activez le lingering une fois :

```bash
loginctl enable-linger $USER
```

Sans systemd (par exemple WSL sans systemd activé), lancez `python3 craftbot.py start` après chaque démarrage.

### macOS : l'installateur est bloqué

L'installateur n'est pas encore signé. Sous macOS 15 ou ultérieur, essayez de l'ouvrir une fois, puis ouvrez **Réglages Système > Confidentialité et sécurité** et cliquez sur **Ouvrir quand même** (Open Anyway). Sous macOS 12 à 14, faites un clic droit sur l'app et choisissez **Ouvrir** (Open).

### Windows : SmartScreen bloque l'installateur

Cliquez sur **Informations complémentaires** (More info), puis sur **Exécuter quand même** (Run anyway). L'avertissement apparaît parce que l'installateur n'est pas encore signé.

### Windows : `python` ouvre le Microsoft Store

Python n'est pas installé. Utilisez l'installateur, ou installez Python depuis [python.org](https://www.python.org/downloads/) puis lancez `py craftbot.py install`.

### Stocker les données de CraftBot ailleurs

Avant l'installation, définissez `CRAFTBOT_HOME` sur un dossier pour y conserver toutes les données de CraftBot et les environnements d'exécution téléchargés, par exemple sur un disque plus grand. Le démarrage automatique conserve ce réglage.

### Fonctions de navigateur (Playwright)

Le Mini Browser et l'automatisation du navigateur utilisent le Chromium de Playwright. Si son téléchargement échoue, le reste de CraftBot fonctionne quand même. Relancez `python craftbot.py install` plus tard pour réessayer.
