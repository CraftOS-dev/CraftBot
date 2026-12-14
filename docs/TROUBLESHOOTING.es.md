# 🔧 Solución de problemas y preguntas frecuentes

**Empieza por el log.** `python craftbot.py logs` muestra las últimas 50 líneas (más con `logs -n 200`). Si `install` o `start` fallan, muestran el final del log y terminan con un error. `python craftbot.py doctor` revisa cada paso de la instalación sin cambiar nada. En el instalador, haz clic en **Open log**.

**Volver a ejecutar la instalación es seguro.** `python craftbot.py install` omite los pasos que ya se completaron y reintenta el resto. En el instalador, haz clic en **Repair**.

### Los puertos 7925 o 7926 ya están en uso

CraftBot pasa a los siguientes puertos libres y muestra la dirección que debes abrir. Para elegir los puertos tú mismo:

```bash
python craftbot.py start --frontend-port 8925 --backend-port 8926
```

### Proxy o red corporativa

Todas las descargas (Python, pip, npm, Node.js) usan las variables de proxy estándar. Defínelas en la misma terminal antes de instalar:

```bash
# macOS y Linux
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

Las redes que inspeccionan el tráfico TLS no requieren ningún paso adicional: CraftBot confía en los certificados del almacén de certificados de tu sistema operativo.

### Descargas lentas o bloqueadas (por ejemplo, en China continental)

Antes de instalar, dirige las descargas a mirrors:

| Variable | Uso | Ejemplo |
|---|---|---|
| `PIP_INDEX_URL` | Paquetes de Python | `https://pypi.tuna.tsinghua.edu.cn/simple` |
| `npm_config_registry` | Paquetes de npm | `https://registry.npmmirror.com` |
| `HF_ENDPOINT` | Modelo de embeddings | `https://hf-mirror.com` |
| `CRAFTBOT_MIRRORS` | Descargas de Python, Node.js, PocketBase y el modelo de embeddings | ver abajo |

`CRAFTBOT_MIRRORS` es una lista, separada por punto y coma, de reescrituras de URL con el formato `prefix=replacement` (prefijo=sustitución):

```bash
export CRAFTBOT_MIRRORS="https://github.com/=https://<your-github-proxy>/https://github.com/;https://nodejs.org/dist/=https://npmmirror.com/mirrors/node/"
```

Los paquetes de Python y el modelo de embeddings de la memoria se siguen verificando con checksums SHA-256 fijados, así que un mirror no puede cambiarlos. Los runtimes de Python y Node.js no están fijados, así que para ellos usa solo un mirror de confianza. En Windows PowerShell, define las variables con `$env:NAME = "value"` en lugar de `export`.

### Servidor sin escritorio

Instala desde el código fuente en el servidor sin abrir un navegador:

```bash
python3 craftbot.py install --no-open-browser
```

CraftBot escucha en `localhost` y solo acepta conexiones del navegador dirigidas a `localhost`. Para usarlo desde tu propio equipo, abre un túnel SSH que reenvíe ambos puertos con los mismos números y luego abre http://localhost:7925 en tu equipo:

```bash
ssh -L 7925:localhost:7925 -L 7926:localhost:7926 user@server
```

`CRAFTBOT_BIND_HOST` hace que CraftBot escuche en otra interfaz de red (la imagen de Docker usa `0.0.0.0`). Para el acceso remoto, el túnel SSH sigue siendo la vía recomendada.

### Linux: CraftBot no arranca después de reiniciar

El autoinicio es un servicio de usuario de systemd, por lo que necesita una sesión de usuario de systemd. Para que CraftBot arranque al encender el equipo sin iniciar sesión, y siga funcionando después de cerrarla, activa lingering una vez:

```bash
loginctl enable-linger $USER
```

Sin systemd (por ejemplo, en WSL con systemd desactivado), ejecuta `python3 craftbot.py start` después de cada arranque.

### macOS: el instalador está bloqueado

El instalador todavía no tiene firma de código. En macOS 15 o posterior, intenta abrirlo una vez, luego abre **Ajustes del Sistema > Privacidad y seguridad** y haz clic en **Abrir igualmente** (Open Anyway). En macOS 12 a 14, haz clic derecho en la app y elige **Abrir** (Open).

### Windows: SmartScreen bloquea el instalador

Haz clic en **Más información** (More info) y luego en **Ejecutar de todas formas** (Run anyway). El aviso aparece porque el instalador todavía no tiene firma de código.

### Windows: `python` abre Microsoft Store

Python no está instalado. Usa el instalador, o instala Python desde [python.org](https://www.python.org/downloads/) y ejecuta `py craftbot.py install`.

### Guardar los datos de CraftBot en otro lugar

Antes de instalar, define `CRAFTBOT_HOME` con una carpeta para guardar allí todos los datos de CraftBot y los runtimes descargados, por ejemplo en un disco más grande. El autoinicio conserva este ajuste.

### Funciones de navegador (Playwright)

El Mini Browser y la automatización del navegador usan el Chromium de Playwright. Si su descarga falla, el resto de CraftBot sigue funcionando. Vuelve a ejecutar `python craftbot.py install` más tarde para reintentarlo.
