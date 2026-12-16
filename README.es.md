# PerpBTCLighter

🌐 [English](README.md) · [Português](README.pt-BR.md) · **Español**

Bot en Python para el **perpetuo de BTC en Lighter** (liquidación en USDC). Corre esta estrategia: la tendencia EMA elige el lado y la onda UT Bot 30m elige el timing, así que la posición solo se mantiene mientras ambos coinciden — los rebotes contra la tendencia salen a flat y reentran cuando la onda se realinea. Una EMA opuesta confirmada en velas cerradas de 15 min cierra la posición y solo entonces abre el lado opuesto.

La diferencia es la ejecución. Lighter no cobra **gas ni comisiones de trading**, así que el stop puede reajustarse libremente: tras el stop inicial del 1%, el bot lo mueve a **breakeven en +1%** y luego lo hace **trailing 0,5% detrás del mejor precio**, modificando la orden nativa de stop en el sitio cada vez que el ratchet mejora. Sin LLM, sin navegador.

> El modo live coloca órdenes reales y puede perder el margen. Un stop nativo no garantiza el precio de ejecución ni evita toda liquidación. Empieza con la verificación de solo lectura; no es un backtest.

## Cómo funciona

1. **Señal:** el bot lee 1500 velas cerradas de 15 min de BTCUSDT en Aster. La tendencia usa las últimas 500: conversión Heikin-Ashi y bandas EMA de 21 periodos sobre máximos y mínimos, con filtro de pendiente, confirmadas por 2 velas cerradas consecutivas. Una confirmación de tendencia alcista en 1h ayuda a filtrar el cambio de sesgo bajista a alcista; una señal de reversión reciente en dirección opuesta puede aplazar la entrada. El timing viene del UT Bot 2026 en velas de 30m agregadas del mismo historial (motor dual: compra Key 2 / ATR 300, venta Key 2 / ATR 1). El estado deseado es el lado de la EMA solo mientras el UT coincide, y flat en caso contrario (`--no-ut-timing` mantiene solo la tendencia EMA).
2. **Ejecución:** las entradas son órdenes market IOC con precio límite de peor ejecución 0,5% más allá del mark, dimensionadas por la regla de margen siguiente, tras fijar **apalancamiento aislado** (defecto 10x) en el mercado BTC. El llenado se confirma consultando la posición; un IOC sin fill deja el bot flat. Tras una salida por stop (o cierre manual) el mismo lado queda bloqueado hasta que el estado deseado pase por flat (o cambie el lado de la EMA, tras cierre manual); una salida en rebote puede reentrar en el mismo lado en cuanto el UT se realinee. El primer ciclo tras arrancar solo observa (y predefine el apalancamiento aislado); después el bucle corre cada 5 segundos, actualizando la señal solo cuando cierra una nueva vela de 15 min (caché entre cierres, HTTP keep-alive, backoff en errores), mientras el trailing del stop se verifica en cada bucle contra el mark. Posición + saldo libre vienen de una sola llamada de cuenta por bucle; el mark usa el endpoint de mercado único; la existencia del stop nativo se reverifica cada ~30s (si desaparece, se recoloca o se cierra la posición).
3. **Protección:** un stop-loss nativo reduce-only se coloca inmediatamente tras la entrada, al 1% del precio de entrada (`--stop-bps 100`). **Si el stop no puede colocarse, la posición se cierra al instante** — el bot nunca mantiene una posición sin protección. Si el stop registrado desaparece de las órdenes abiertas, el bot lo recoloca una vez y cierra la posición si falla. Con el trade 1% en ganancia (`--breakeven-bps 100`; `0` desactiva), el stop va al precio de entrada y luego hace trailing 0,5% detrás del mejor precio observado (`--trail-bps 50`; `0` mantiene solo breakeven), solo apretando — nunca afloja — y modificando solo cuando la mejora es de al menos 0,05% del precio, para evitar spam de API. Una modificación fallida mantiene el stop anterior y reintenta en el siguiente bucle. Mantén el estado privado entre reinicios, corre una sola instancia por cuenta y no operes el mismo mercado BTC manualmente con el bot encendido.
4. **Informe + controles manuales + MCP:** una página diaria (EN/PT/ES) con botones manuales de Abrir/Cerrar, Pausar/Reanudar y Parar tras una contraseña de control, más un servidor MCP para que un asistente de IA consulte el bot y (con contraseña) envíe los mismos comandos manuales por HTTPS. Ver abajo.

### Por qué breakeven + trailing aquí

Base de backtest (125 días de BTC 15m, EMA confirmación 2 + timing UT, retorno sobre el nocional): solo stop inicial del 1% **+37,0%** (drawdown −6,8%); solo breakeven **+23,1%**; breakeven + trailing del 0,5% **+39,6%** (drawdown −5,6%). En venues donde cada movimiento de stop cuesta gas, solo breakeven es el compromiso habitual. En Lighter los movimientos son gratis, así que el trailing compensa. El rendimiento pasado no es garantía.

| Archivo | Responsabilidad |
|---|---|
| `lighter_signals.py` | Reglas de entrada y filtros de tendencia/reversión |
| `lighter_client.py` | Wrapper SDK/REST de Lighter: mercado, cuenta, órdenes, stops |
| `lighter_bot.py` | Coordinación, máquina de estados, sizing, gestión de stop/trailing |
| `lighter_report.py` | Informe en texto en hora de São Paulo |
| `lighter_daily.py` / `report_web/` | Datos diarios y página (EN, PT, ES) |
| `report_refresh.py` | Endpoint local tras los botones "Actualizar ahora" y manuales |
| `mcp_server.py` | Servidor MCP (streamable HTTP, loopback) para Muse |

## Instalar y verificar sin riesgo de orden

Requiere Python 3.10+.

```bash
git clone https://github.com/<owner>/PerpBTCLighter.git
cd PerpBTCLighter
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v

umask 077
mkdir -p state
export STATE_DIRECTORY="$PWD/state"
python lighter_bot.py --check
```

`--check` es de solo lectura: trae la señal y el mercado BTC en vivo (índice de mercado 1, 5 decimales de tamaño, 1 decimal de precio, mínimo 0,00007 BTC y 10 USDC al momento de escribir) y, cuando hay credenciales, la posición y el USDC libre de la cuenta. Sin credenciales usa solo datos públicos y no envía órdenes.

## Configurar la clave API de Lighter para el modo live

1. Deposita USDC en Lighter y crea una **clave API** en [app.lighter.xyz/apikeys](https://app.lighter.xyz/apikeys). Usa un índice entre **4 y 254** (0–3 están reservados a las apps web/móvil). Guarda la clave privada de la API cuando se muestre — se muestra una sola vez.
2. Encuentra tu **índice de cuenta** (mostrado en la misma página de claves API / detalles de la cuenta).
3. Provisiona tres archivos de credencial, modo `600`, en una carpeta que solo lea el usuario del bot (`700`), fuera del checkout — en producción prefiere credenciales de systemd (`LoadCredential=`), que el bot lee de `$CREDENTIALS_DIRECTORY`:
   - `account-index` — ej.: `12345`
   - `api-key-index` — ej.: `4`
   - `api-private-key` — la clave privada de la API, una línea

```bash
export CREDENTIALS_DIRECTORY='/ruta/privada/credenciales'
python lighter_bot.py --check   # ahora también lee posición + USDC libre
python lighter_bot.py --live    # defectos: margen 50/60%, 10x aislado, stop 1%, breakeven 1%, trail 0,5%
```

Quien tenga la clave privada de la API puede operar la cuenta (por sí sola no retira a una dirección externa, pero trátala como contraseña). Nunca la envíes a GitHub, chat o logs. Las flags `--account-index` / `--api-key-index` sobrescriben los archivos de índice; la clave solo se lee de su archivo.

> **Aviso de cuenta compartida:** si la misma cuenta de Lighter también corre otras posiciones o bots, el saldo libre de USDC y el margen se comparten. El sizing usa **solo el USDC libre**, así que el margen de otra posición reduce las entradas de este bot — y viceversa. Una subcuenta dedicada evita sorpresas.

### Margen

Cada **nueva** entrada usa el **60% del USDC libre** al momento de entrar (`--margin-pct 60`), redondeado hacia abajo a centavos, pero nunca menos de **50 USDC** (`--margin-usdt 50`): con 50 USDC libres el margen es 50; con 83,33 USDC, 50; con 100 USDC, 60; con 200 USDC, 120. Las posiciones existentes no se redimensionan. Al 10x por defecto el nocional mínimo es $500, muy por encima del mínimo de 10 USDC de Lighter, y sin comisiones las salidas en rebote del timing UT cuestan solo spread/slippage.

Nota de riesgo: margen del 60% a 10x significa que el stop del 1% es el 10% del margen, es decir cerca del **6% de la billetera por trade parado**, y los stops consecutivos componen sobre un saldo menor. El otro 40% queda libre. Por debajo de ~84 USDC libres el piso de 50 USDC es más del 60% (margen 50 con 60 libres: un stop cuesta ~8,3% de la billetera), y el bot no abre si el saldo libre no puede financiar el margen — mantén al menos **~84 USDC libres** para que gobierne la regla del 60%.

## Página diaria y controles manuales

`lighter_daily.py` escribe `summary.json` + `day/AAAA-MM-DD.json` para la página estática en `report_web/` (días de São Paulo, señales recalculadas con la regla del bot, trades y PnL estimado — las comisiones en Lighter son cero; el PnL de cierre se estima por el mark al detectar el cierre, pues los precios de fill no se releen):

```bash
python lighter_daily.py --status "$STATE_DIRECTORY/lighter-status.json" \
    --state "$STATE_DIRECTORY/lighter-state.json" \
    --archive /opt/btclighter/report-archive --out /opt/btclighter/report
```

Los botones **Actualizar ahora** y **Trading manual** (Abrir en la dirección actual de la EMA estando flat, Cerrar posición, Pausar/Reanudar entradas, Parar) pasan por `report_refresh.py` en el puerto loopback **8792** (solo loopback; nginx hace proxy). Los comandos necesitan la contraseña de control en el header `X-Control-Key`; el endpoint la verifica en tiempo constante y escribe un archivo de comando que el bot consume en su siguiente bucle. Una apertura manual usa la regla normal de margen y stop, y se mantiene durante rebotes del UT (el giro de EMA y breakeven/trailing siguen aplicando). Tras un cierre manual el bot no revierte; espera el próximo giro de la EMA. **Pausar** detiene nuevas entradas mientras la gestión de posición y stop continúa; **Parar** cierra cualquier posición abierta Y pausa entradas hasta Reanudar (un Abrir manual sobrescribe pausa/parada como acción humana explícita). Ambos persisten entre reinicios y aparecen en el estado/informe (`paused` + `last_manual`). Límites de seguridad: 5 contraseñas erróneas bloquean los botones 15 minutos, un comando cada 15 segundos, comandos de más de 2 minutos se ignoran y cada uno corre una vez, peticiones de otro sitio se rechazan, el navegador nunca guarda la contraseña.

**Archivo de la contraseña de control:** crea `/etc/btclighter/control-key` (modo 600, al menos 16 caracteres). Si corres otro bot con el mismo mecanismo de control-key, puedes apuntar `--control-key-file` a ese archivo existente y una contraseña controla ambos:

```ini
# /etc/systemd/system/btclighter-refresh.service  (sección [Service])
LoadCredential=control-key:/etc/btclighter/control-key
ExecStart=/opt/btclighter/.venv/bin/python /opt/btclighter/report_refresh.py --port 8792 \
  --request-file /run/btclighter-refresh/request \
  --control-file /run/btclighter-refresh/control.json \
  --control-key-file ${CREDENTIALS_DIRECTORY}/control-key
```

Añade `--manual-command-file /run/btclighter-refresh/control.json` al `ExecStart` del bot. En nginx, sirve el informe bajo su propia ruta secreta y haz proxy de los dos endpoints POST, por ejemplo:

```nginx
location = /btc-report/<token>/refresh {
    limit_except POST { deny all; }
    proxy_pass http://127.0.0.1:8792/refresh;
    proxy_set_header Sec-Fetch-Site $http_sec_fetch_site;
}
location = /btc-report/<token>/control {
    limit_except POST { deny all; }
    proxy_pass http://127.0.0.1:8792/control;
    proxy_set_header Sec-Fetch-Site $http_sec_fetch_site;
}
```

## Servidor MCP (consultar y operar desde un asistente de IA)

`mcp_server.py` es un servidor MCP (Model Context Protocol) streamable-HTTP mínimo, solo stdlib, para que un asistente de IA (por ejemplo Muse) opere el bot conversando: pregunta "¿cómo está el bot?" y recibe el estado en vivo, o di "para" / "abre" y el comando se envía — protegido por contraseña, ver abajo.

**Arquitectura y seguridad.** El servidor escucha en **127.0.0.1:8793** (solo loopback) y se expone únicamente vía nginx con HTTPS. **No guarda credenciales de Lighter y no firma nada**: las herramientas de lectura sirven los archivos de estado/reportes del bot, y las de escritura solo graban el mismo archivo de comando `control.json` que usan los botones del informe. El bot lo consume en su siguiente bucle y aplica sus propias verificaciones (apertura solo flat, lado de la EMA obligatorio, regla de margen, stop nativo) antes de cualquier trade. Tokens y contraseñas nunca se registran. El arranque falla cerrado: un archivo de token/contraseña ausente o demasiado corto aborta el proceso.

**Herramientas.**

| Herramienta | Auth | Semántica |
|---|---|---|
| `bot_status` | token | Fase, precio, señal trend/UT/desired, posición abierta y stop (trigger, fase, mejor precio), bloqueo de entrada, flag pausado, último comando manual, USDC libre, próximo margen, apalancamiento, última apertura/cierre |
| `recent_trades` | token | Entradas más recientes del historial de aperturas/cierres, más nuevas primero (`limit`, defecto 20, máx. 100) |
| `signal_now` | token | Trend / UT / desired / precio más recientes del archivo de estado (sin buscar red) |
| `report_summary` | token | Resumen del informe diario de hoy, o `{available: false}` |
| `manual_open` | token + contraseña | Abre en el siguiente bucle en la dirección actual de la EMA, margen max(50 USDC, 60% del USDC libre) a 10x aislado con stop nativo; se mantiene en rebotes del UT; sobrescribe pausa/parada como acción humana explícita |
| `manual_close` | token + contraseña | Cierra la posición abierta; el bot **sigue operando** después (aplica el bloqueo de reentrada tras cierre manual) |
| `pause_bot` | token + contraseña | Bloquea nuevas entradas hasta reanudar; la posición abierta se mantiene y se gestiona por completo |
| `stop_bot` | token + contraseña | Cierra cualquier posición abierta **y** pausa nuevas entradas hasta `resume_bot` — la parada completa |
| `resume_bot` | token + contraseña | Limpia pausa/parada; las entradas automáticas vuelven en la próxima señal |

**Dos secretos, dos roles.** El **token bearer** (`--mcp-token-file`, al menos 32 caracteres) es acceso solo de lectura: quien lo tiene ve estado, señal e historial, nada más. La **contraseña de control** (`--control-key-file`, el mismo archivo de los botones del informe) protege cada herramienta de escritura además del token. Cinco contraseñas erróneas bloquean las escrituras 15 minutos (ni la correcta pasa durante el bloqueo) y como máximo se acepta un comando de escritura cada 15 segundos. Ambos secretos se comparan en tiempo constante. Si corres otro bot con el mismo mecanismo de control-key, apunta `--control-key-file` a ese archivo existente y comparte una contraseña.

**Setup.** Genera el token una vez en el servidor y guárdalo en un gestor de contraseñas:

```bash
umask 077
mkdir -p /etc/btclighter
python3 -c "import secrets; print(secrets.token_urlsafe(32))" > /etc/btclighter/mcp-token
# contraseña de control: al menos 16 caracteres, modo 600 (omite si reutilizas un control-key existente)
python3 -c "import secrets; print(secrets.token_urlsafe(18))" > /etc/btclighter/control-key
```

```ini
# /etc/systemd/system/btclighter-mcp.service
[Unit]
Description=PerpBTCLighter MCP server
After=network.target

[Service]
User=btclighter
LoadCredential=mcp-token:/etc/btclighter/mcp-token
LoadCredential=control-key:/etc/btclighter/control-key
ExecStart=/opt/btclighter/.venv/bin/python /opt/btclighter/mcp_server.py --port 8793 \
  --status-file /opt/btclighter/state/lighter-status.json \
  --state-file /opt/btclighter/state/lighter-state.json \
  --control-file /run/btclighter-refresh/control.json \
  --archive-dir /opt/btclighter/report-archive \
  --mcp-token-file ${CREDENTIALS_DIRECTORY}/mcp-token \
  --control-key-file ${CREDENTIALS_DIRECTORY}/control-key
Restart=on-failure

[Install]
WantedBy=multi-user.target
```

Expónlo solo vía nginx con TLS — el endpoint público debe ser HTTPS, nunca HTTP plano, porque el token bearer viaja en un header. Se recomienda rate limiting en nginx (`limit_req`) en esta location:

```nginx
limit_req_zone $binary_remote_addr zone=btcmcp:10m rate=30r/m;
location /btc-mcp/ {
    limit_req zone=btcmcp burst=10 nodelay;
    proxy_pass http://127.0.0.1:8793/mcp;
    proxy_http_version 1.1;
    proxy_set_header Authorization $http_authorization;
    proxy_set_header Content-Type $content_type;
}
```

**Conectando un cliente.** En el setup de conectores de tu cliente MCP, añade un servidor MCP remoto con URL `https://<tu-servidor>/btc-mcp/` y el token bearer como credencial de Authorization. Ingresa el token solo ahí — nunca en chat, en este repo ni en archivos commiteados. El asistente entonces lee el estado solo con el token; para abrir/cerrar/pausar/parar/reanudar también debe proporcionar la contraseña de control por comando, así que mantén esa contraseña fuera de la config del conector y entrégala solo cuando quieras una acción real.

**Rotación.** Reemplaza el archivo del token y `systemctl restart btclighter-mcp` para rotar la lectura; reemplaza el control-key y reinicia `btclighter-mcp` y `btclighter-refresh` para rotar la contraseña. Los valores viejos dejan de funcionar inmediatamente al reiniciar.

## Notas de despliegue (systemd)

Layout sugerido en el servidor: carpeta de instalación `/opt/btclighter`, servicios `btclighter` (bot), `btclighter-refresh` (endpoint del informe), `btclighter-mcp`, más un timer corriendo `lighter_daily.py` + `lighter_report.py` cada 30 minutos.

```ini
# /etc/systemd/system/btclighter.service
[Unit]
Description=PerpBTCLighter BTC bot on Lighter
After=network-online.target

[Service]
User=btclighter
StateDirectory=btclighter
LoadCredential=account-index:/etc/btclighter/account-index
LoadCredential=api-key-index:/etc/btclighter/api-key-index
LoadCredential=api-private-key:/etc/btclighter/api-private-key
ExecStart=/opt/btclighter/.venv/bin/python /opt/btclighter/lighter_bot.py --live \
  --manual-command-file /run/btclighter-refresh/control.json
Restart=on-failure
RestartSec=10

[Install]
WantedBy=multi-user.target
```

Los defectos ya codifican margen 50/60%, 10x aislado, stop 1%, breakeven 1%, trail 0,5%, timing UT activado — solo añade flags para cambiarlos. Despliega flat si es posible (una posición abierta bajo otras reglas saldrá en rebote en el primer ciclo si el UT no coincide), mantén siempre la carpeta de estado y corre una sola instancia. Antes del primer live, verifica con `--check` que el índice de cuenta, el USDC libre y la señal se ven bien, y observa la primera entrada/colocación de stop en el journal: la colocación de órdenes, la semántica de modificación del stop y la confirmación de fill solo pueden verificarse por completo con credenciales reales.
