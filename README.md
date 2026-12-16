# PerpBTCLighter

🌐 **English** · [Português](README.pt-BR.md) · [Español](README.es.md)

A Python bot for the **BTC perpetual on Lighter** (USDC-settled). It runs this strategy: the EMA trend picks the side and the UT Bot 30m wave picks the timing, so a position is held only while both agree — countertrend bounces exit to flat and re-enter when the wave realigns. An opposite EMA confirmed on closed 15-min candles closes the position and only then opens the opposite side.

The difference is execution. Lighter charges **no gas and no trading fees**, so the stop can be readjusted freely: after the initial 1% stop, the bot moves it to **breakeven at +1%** and then **trails it 0.5% behind the best price**, modifying the native stop order in place whenever the ratchet improves it. No LLM, no browser.

> Live mode places real orders and can lose the margin. A native stop does not guarantee the fill price and does not prevent every liquidation. Start with the read-only check; it is not a backtest.

## How it works

1. **Signal:** the bot reads 1500 closed 15-min BTCUSDT candles from Aster. The trend uses the last 500: Heikin-Ashi conversion and 21-period EMA bands over highs and lows, with a slope filter, confirmed by 2 consecutive closed candles. A 1h uptrend confirmation helps filter the switch from a bearish to a bullish bias; a recent reversal signal in the opposite direction can defer the entry. Timing comes from the UT Bot 2026 on 30m candles aggregated from the same history (dual engine: buy Key 2 / ATR 300, sell Key 2 / ATR 1). The desired state is the EMA side only while UT agrees with it, and flat otherwise (`--no-ut-timing` holds on the EMA trend alone).
2. **Execution:** entries are IOC market orders with a worst-price bound 0.5% through the mark, sized by the margin rule below, after setting **isolated leverage** (default 10x) on the BTC market. The fill is confirmed by polling the position; an unfilled IOC leaves the bot flat. After a stop-loss exit (or a manual close) the same side stays blocked until the desired state passes through flat (or the EMA side changes, after a manual close); a bounce exit may re-enter the same side as soon as UT realigns. The first cycle after start only observes (and pre-sets isolated leverage); after that the loop runs every 5 seconds, refreshing the signal only when a new 15-min candle closes (cached between closes, keep-alive HTTP, backoff on errors) while stop trailing is checked every loop against the mark. Position + free balance come from one account call per loop; mark price uses the single-market endpoint; native-stop liveness is re-checked every ~30s (a vanished stop is then re-placed or the position closed).
3. **Protection:** a native reduce-only stop-loss is placed immediately after the entry fills, 1% from the entry price (`--stop-bps 100`). **If the stop cannot be placed, the position is closed immediately** — the bot never holds an unprotected position. If the recorded stop later disappears from the open orders, the bot re-places it once and closes the position if that fails. Once the trade is 1% in profit (`--breakeven-bps 100`; `0` disables), the stop moves to the entry price and then trails 0.5% behind the best observed price (`--trail-bps 50`; `0` keeps breakeven only), ratcheting only — it never loosens — and modifying only when the improvement is at least 0.05% of price, to avoid API spam. A failed modify keeps the previous stop live and retries on the next loop. Keep the private state between restarts, run only one instance per account, and do not trade the same BTC market manually while the bot runs.
4. **Report + manual controls + MCP:** a daily report page (EN/PT/ES) with manual Open/Close, Pause/Resume and Stop buttons behind a control password, plus an MCP server so an AI assistant can query the bot and (password-gated) send the same manual commands over HTTPS. See below.

### Why breakeven + trailing here

Backtest basis (125 days of BTC 15m, EMA confirm-2 + UT timing, return on notional): initial 1% stop only **+37.0%** (drawdown −6.8%); breakeven-only **+23.1%**; breakeven + 0.5% trailing **+39.6%** (drawdown −5.6%). On venues where each stop move costs gas, breakeven-only is the usual compromise. On Lighter moves are free, so trailing is worth it. Past performance is not a guarantee.

| File | Responsibility |
|---|---|
| `lighter_signals.py` | Entry rules and trend/reversal filters |
| `lighter_client.py` | Lighter SDK/REST wrapper: market data, account, orders, stops |
| `lighter_bot.py` | Coordination, state machine, sizing, stop/trailing management |
| `lighter_report.py` | Text report in São Paulo time |
| `lighter_daily.py` / `report_web/` | Daily data and page (EN, PT, ES) |
| `report_refresh.py` | Local endpoint behind the "Refresh now" and manual buttons |
| `mcp_server.py` | MCP server (streamable HTTP, loopback) for Muse |

## Install and check with no order risk

Requires Python 3.10+.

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

`--check` is read-only: it fetches the signal and the live BTC market (market index 1, size decimals 5, price decimals 1, minimum base 0.00007 BTC, minimum quote 10 USDC at the time of writing) and, when credentials exist, the account position and free USDC. Without credentials it uses public data only and sends no orders.

## Set up the Lighter API key for live mode

1. Deposit USDC on Lighter and create an **API key** at [app.lighter.xyz/apikeys](https://app.lighter.xyz/apikeys). Use an index between **4 and 254** (0–3 are reserved for the web/mobile apps). Save the API private key when it is shown — it is shown once.
2. Find your **account index** (shown on the same API keys page / account details).
3. Provision three credential files, mode `600`, in a folder only the bot's user can read (`700`), outside the checkout — in production prefer systemd credentials (`LoadCredential=`), which the bot reads from `$CREDENTIALS_DIRECTORY`:
   - `account-index` — e.g. `12345`
   - `api-key-index` — e.g. `4`
   - `api-private-key` — the API private key, one line

```bash
export CREDENTIALS_DIRECTORY='/private/path/to/credentials'
python lighter_bot.py --check   # now also reads position + free USDC
python lighter_bot.py --live    # defaults: margin 50/60%, 10x isolated, stop 1%, breakeven 1%, trail 0.5%
```

Anyone with the API private key can trade the account (it cannot withdraw to an external address by itself, but treat it as a password). Never send it to GitHub, chat or logs. `--account-index` / `--api-key-index` flags override the index files; the key itself is only ever read from its file.

> **Shared account warning:** if the same Lighter account also runs other positions or bots, the free USDC balance and margin are shared. Sizing uses **free USDC only**, so another position's margin reduces this bot's entries — and this bot's margin reduces what is available elsewhere. A dedicated sub-account avoids surprises.

### Margin

Each **new** entry uses **60% of the free USDC** at entry time (`--margin-pct 60`), rounded down to cents, but never less than **50 USDC** (`--margin-usdt 50`): with 50 USDC free the margin is 50; with 83.33 USDC, 50; with 100 USDC, 60; with 200 USDC, 120. Existing positions are not resized. At the default 10x the minimum notional is $500, far above Lighter's 10 USDC minimum quote, and with zero fees the UT-timing bounce exits cost only spread/slippage.

Risk note: 60% margin at 10x means the 1% stop is 10% of the margin, i.e. about **6% of the wallet per stopped trade**, and consecutive stops compound on a shrinking balance. The other 40% stays free. Below ~84 USDC free the 50 USDC floor is more than 60% (50 margin on 60 free means a stop costs ~8.3% of the wallet), and the bot will not open if free balance cannot fund the margin — keep at least **~84 USDC free** so the 60% rule governs.

## Daily page and manual controls

`lighter_daily.py` writes `summary.json` + `day/YYYY-MM-DD.json` for the static page in `report_web/` (São Paulo days, signals recomputed with the bot's rule, trades and estimated PnL — Lighter fees are zero; close PnL is estimated from the mark at close detection, since fill prices are not read back):

```bash
python lighter_daily.py --status "$STATE_DIRECTORY/lighter-status.json" \
    --state "$STATE_DIRECTORY/lighter-state.json" \
    --archive /opt/btclighter/report-archive --out /opt/btclighter/report
```

The page's **Refresh now** and **Manual trading** buttons (Open in the current EMA direction while flat, Close position, Pause/Resume entries, Stop) go through `report_refresh.py` on loopback port **8792** (loopback only; nginx proxies it). Commands need the control password in the `X-Control-Key` header; the endpoint checks it constant-time and writes a command file the bot consumes on its next loop. A manual open uses the normal margin rule and stop, and holds through UT bounces (EMA flip and breakeven/trailing still apply). After a manual close the bot does not reverse; it waits for the next EMA flip. **Pause** stops new entries while position and stop management continue; **Stop** closes any open position AND pauses entries until Resume (a manual Open overrides pause/stop as an explicit human action). Both persist across restarts and show in the status/report (`paused` + `last_manual`). Safety limits: 5 wrong passwords lock the buttons for 15 minutes, one command per 15 seconds, commands older than 2 minutes are ignored and each runs once, cross-site requests are refused, the browser never stores the password.

**Control password file:** create `/etc/btclighter/control-key` (mode 600, at least 16 characters). If you run another bot with the same control-key mechanism, you may point `--control-key-file` at that existing file so one password controls both:

```ini
# /etc/systemd/system/btclighter-refresh.service  ([Service] section)
LoadCredential=control-key:/etc/btclighter/control-key
ExecStart=/opt/btclighter/.venv/bin/python /opt/btclighter/report_refresh.py --port 8792 \
  --request-file /run/btclighter-refresh/request \
  --control-file /run/btclighter-refresh/control.json \
  --control-key-file ${CREDENTIALS_DIRECTORY}/control-key
```

Add `--manual-command-file /run/btclighter-refresh/control.json` to the bot's `ExecStart`. In nginx, serve the report under its own secret path and proxy the two POST endpoints, for example:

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

## MCP server (query and operate from an AI assistant)

`mcp_server.py` is a minimal streamable-HTTP MCP (Model Context Protocol) server, stdlib only, so an AI assistant (for example Muse) can operate the bot conversationally: ask "how is the bot?" and get live status, or say "stop" / "open" and have the command sent — password-gated, see below.

**Architecture and safety.** The server binds **127.0.0.1:8793** (loopback only) and is exposed solely through nginx over HTTPS. It holds **no Lighter credentials and signs nothing**: read tools serve the bot's status/state/report files, and write tools only drop the same `control.json` command file the report buttons use. The bot consumes it on its next loop and applies its own checks (flat-only opens, EMA side required, margin rule, native stop) before anything trades. Tokens and passwords are never logged. Startup fails closed: a missing or too-short token/control-key file aborts the process.

**Tools.**

| Tool | Auth | Semantics |
|---|---|---|
| `bot_status` | token | Phase, price, trend/UT/desired signal, open position and stop (trigger, phase, best price), entry block, paused flag, last manual action, free USDC, next margin, leverage, last open/close |
| `recent_trades` | token | Most recent open/close history entries, newest first (`limit`, default 20, max 100) |
| `signal_now` | token | Latest trend / UT / desired / price from the status file (no network fetch) |
| `report_summary` | token | Today's daily report summary, or `{available: false}` |
| `manual_open` | token + password | Open at the next loop in the current EMA direction, sized max(50 USDC, 60% of free USDC) at 10x isolated with the native stop; holds through UT bounces; overrides pause/stop as an explicit human action |
| `manual_close` | token + password | Close the open position; the bot **keeps trading** afterwards (manual-close entry block applies) |
| `pause_bot` | token + password | Block new entries until resumed; an open position is kept and fully managed |
| `stop_bot` | token + password | Close any open position **and** pause new entries until `resume_bot` — the full stop |
| `resume_bot` | token + password | Clear pause/stop; automatic entries resume on the next signal |

**Two secrets, two roles.** The **bearer token** (`--mcp-token-file`, at least 32 characters) is read-only access: whoever holds it can see status, signal and trade history, nothing more. The **control password** (`--control-key-file`, the same file the report buttons use) gates every write tool on top of the token. Five wrong passwords lock writes for 15 minutes (even the correct one is refused during the lock), and at most one write command is accepted per 15 seconds. Both secrets are compared in constant time. If you run another bot with the same control-key mechanism, point `--control-key-file` at that existing file to share one password.

**Setup.** Generate the token once on the server and keep it in a password manager:

```bash
umask 077
mkdir -p /etc/btclighter
python3 -c "import secrets; print(secrets.token_urlsafe(32))" > /etc/btclighter/mcp-token
# control password: at least 16 characters, mode 600 (skip if reusing an existing control-key file)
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

Expose it only through nginx TLS — the public endpoint must be HTTPS, never plain HTTP, since the bearer token travels in a header. Adding nginx rate limiting (`limit_req`) on this location is recommended:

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

**Connecting a client.** In your MCP client's connector setup, add a remote MCP server with URL `https://<your-server>/btc-mcp/` and the bearer token as its Authorization credential. Enter the token only there — never in chat, in this repo, or in any file that gets committed. The assistant can then read status with the token alone; for open/close/pause/stop/resume it must also supply the control password per command, so keep that password out of the connector config and provide it only when you actually want an action taken.

**Rotation.** Replace the token file and `systemctl restart btclighter-mcp` to rotate read access; replace the control-key file and restart both `btclighter-mcp` and `btclighter-refresh` to rotate the password. Old values stop working immediately at restart.

## Deploy notes (systemd)

Suggested layout on the server: install dir `/opt/btclighter`, services `btclighter` (bot), `btclighter-refresh` (report endpoint), `btclighter-mcp`, plus a timer running `lighter_daily.py` + `lighter_report.py` every 30 minutes.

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

Defaults already encode margin 50/60%, 10x isolated, stop 1%, breakeven 1%, trail 0.5%, UT timing on — only add flags to change them. Deploy while flat if possible (a position opened under different rules will bounce-exit on the first cycle if UT disagrees), always keep the state directory, and run a single instance. Before the first live run, verify with `--check` that the account index, free USDC and signal look right, and watch the first entry/stop placement in the journal: order placement, stop modification semantics and fill confirmation can only be fully verified with real credentials.
