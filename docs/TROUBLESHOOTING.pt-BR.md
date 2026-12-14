# 🔧 Solução de problemas e dúvidas comuns

**Comece pelo log.** `python craftbot.py logs` mostra as últimas 50 linhas (mais com `logs -n 200`). Quando `install` ou `start` falha, o comando mostra o final do log e termina com erro. `python craftbot.py doctor` verifica cada etapa da instalação sem alterar nada. No instalador, clique em **Open log**.

**Executar a instalação de novo é seguro.** `python craftbot.py install` pula as etapas que já deram certo e tenta novamente apenas o restante. No instalador, clique em **Repair**.

### As portas 7925 ou 7926 já estão em uso

O CraftBot passa para as próximas portas livres e mostra o endereço a abrir. Para escolher as portas você mesmo:

```bash
python craftbot.py start --frontend-port 8925 --backend-port 8926
```

### Proxy ou rede corporativa

Todos os downloads (Python, pip, npm, Node.js) usam as variáveis de proxy padrão. Defina-as no mesmo terminal antes de instalar:

```bash
# macOS e Linux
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

Redes que inspecionam o tráfego TLS não exigem nenhum passo extra: o CraftBot confia nos certificados do repositório de certificados do seu sistema operacional.

### Downloads lentos ou bloqueados (por exemplo, na China continental)

Antes de instalar, aponte os downloads para mirrors:

| Variável | Uso | Exemplo |
|---|---|---|
| `PIP_INDEX_URL` | Pacotes Python | `https://pypi.tuna.tsinghua.edu.cn/simple` |
| `npm_config_registry` | Pacotes npm | `https://registry.npmmirror.com` |
| `HF_ENDPOINT` | Modelo de embeddings | `https://hf-mirror.com` |
| `CRAFTBOT_MIRRORS` | Downloads de Python, Node.js, PocketBase e do modelo de embeddings | veja abaixo |

`CRAFTBOT_MIRRORS` é uma lista, separada por ponto e vírgula, de reescritas de URL no formato `prefix=replacement` (prefixo=substituição):

```bash
export CRAFTBOT_MIRRORS="https://github.com/=https://<your-github-proxy>/https://github.com/;https://nodejs.org/dist/=https://npmmirror.com/mirrors/node/"
```

Os pacotes Python e o modelo de embeddings da memória continuam sendo verificados por checksums SHA-256 fixados, então um mirror não consegue alterá-los. Os runtimes de Python e Node.js não são fixados, então use para eles apenas um mirror de confiança. No Windows PowerShell, defina as variáveis com `$env:NAME = "value"` em vez de `export`.

### Servidor sem desktop

Instale pelo código-fonte no servidor sem abrir um navegador:

```bash
python3 craftbot.py install --no-open-browser
```

O CraftBot escuta em `localhost` e só aceita conexões do navegador endereçadas a `localhost`. Para usá-lo no seu próprio computador, abra um túnel SSH que encaminhe as duas portas com os mesmos números e depois abra http://localhost:7925 no seu computador:

```bash
ssh -L 7925:localhost:7925 -L 7926:localhost:7926 user@server
```

`CRAFTBOT_BIND_HOST` faz o CraftBot escutar em outra interface de rede (a imagem Docker usa `0.0.0.0`). Para acesso remoto, o túnel SSH continua sendo o caminho recomendado.

### Linux: o CraftBot não inicia depois de reiniciar

O autoinício é um serviço de usuário do systemd, por isso precisa de uma sessão de usuário do systemd. Para que o CraftBot inicie no boot sem login e continue rodando depois do logout, ative o lingering uma vez:

```bash
loginctl enable-linger $USER
```

Sem systemd (por exemplo, no WSL com o systemd desativado), execute `python3 craftbot.py start` depois de cada boot.

### macOS: o instalador é bloqueado

O instalador ainda não tem assinatura de código. No macOS 15 ou posterior, tente abri-lo uma vez, depois abra **Ajustes do Sistema > Privacidade e Segurança** e clique em **Abrir Mesmo Assim** (Open Anyway). No macOS 12 a 14, clique com o botão direito no app e escolha **Abrir** (Open).

### Windows: o SmartScreen bloqueia o instalador

Clique em **Mais informações** (More info) e depois em **Executar assim mesmo** (Run anyway). O aviso aparece porque o instalador ainda não tem assinatura de código.

### Windows: `python` abre a Microsoft Store

O Python não está instalado. Use o instalador, ou instale o Python pelo [python.org](https://www.python.org/downloads/) e execute `py craftbot.py install`.

### Guardar os dados do CraftBot em outro lugar

Antes de instalar, defina `CRAFTBOT_HOME` com uma pasta para guardar ali todos os dados do CraftBot e os runtimes baixados, por exemplo em um disco maior. O autoinício mantém essa configuração.

### Recursos de navegador (Playwright)

O Mini Browser e a automação do navegador usam o Chromium do Playwright. Se o download dele falhar, o restante do CraftBot continua funcionando. Execute `python craftbot.py install` de novo mais tarde para tentar outra vez.
