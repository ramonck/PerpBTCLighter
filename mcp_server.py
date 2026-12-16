"""Minimal MCP (Model Context Protocol) server for the BTC perp bot on Lighter.

Transport choice: streamable HTTP implemented with the standard library only
(http.server), no new dependencies. The bot's other local endpoints
(report_refresh.py) are stdlib-only too, and this server needs just one
endpoint -- POST /mcp speaking JSON-RPC 2.0 -- so pulling in an MCP SDK (and
its dependency tree) for initialize/ping/tools/list/tools/call would add
supply-chain and upgrade surface to a process that can move real money.
Deliberate limitations of this minimal implementation: no SSE streaming or
server-initiated messages (GET /mcp is 405), no sessions (no Mcp-Session-Id;
every request is authenticated independently), no batch arrays (rejected with
a JSON-RPC error; batching was also removed from newer MCP revisions), and no
resources/prompts/sampling -- tools only.

Security posture mirrors report_refresh.py, the report page's button endpoint:
  * binds loopback by default (127.0.0.1:8793); put a reverse proxy with TLS
    in front before exposing it anywhere else;
  * every request needs `Authorization: Bearer <token>` matching
    --mcp-token-file (>= 32 chars, enforced at startup, compared in constant
    time). Missing/wrong token => HTTP 401, nothing executes;
  * write tools (manual_open/manual_close/pause_bot/stop_bot/resume_bot) additionally
    need a `password` argument matching --control-key-file -- the same
    control key as the report buttons -- compared in constant time. Five
    wrong passwords lock writes for 15 minutes (during the lock even the
    correct password is refused), and at most one write command is accepted
    per 15 seconds;
  * startup fails closed: a missing/short token file or a missing/short
    control key file aborts the process rather than serving read-only or
    unauthenticated. There is intentionally no --allow-no-control-key flag;
  * tokens and passwords are never logged (method/tool names and outcomes
    only), and this process holds NO Lighter credentials and signs nothing.
    Writes only drop a control.json command file ({id, action, time}, the
    same format report_refresh.py writes) that the bot consumes on its next
    loop, applying its own checks before anything trades.

Secrets may come from systemd credentials instead of explicit paths: when
--mcp-token-file / --control-key-file are unset, $CREDENTIALS_DIRECTORY/
mcp-token and $CREDENTIALS_DIRECTORY/control-key are used.

    python mcp_server.py --status-file lighter-status.json \
        --state-file lighter-state.json --control-file control.json \
        --archive-dir report-data --mcp-token-file /etc/btclighter/mcp-token \
        --control-key-file /etc/btclighter/control-key
"""
import argparse
import hmac
import json
import logging
import os
import threading
import time
import uuid
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from zoneinfo import ZoneInfo

log = logging.getLogger('perpbtclighter.mcp')

PROTOCOL_VERSION = '2025-03-26'
SERVER_INFO = dict(name='perpbtclighter', version='1.0.0')
MIN_TOKEN_LENGTH = 32
MIN_CONTROL_KEY_LENGTH = 16        # same floor report_refresh.py enforces
MAX_FAILURES, LOCKOUT = 5, 15 * 60  # 5 wrong passwords = 15 min lock
CONTROL_COOLDOWN = 15              # one accepted write command per 15 s
MAX_BODY = 1 << 20
ZONE = ZoneInfo('America/Sao_Paulo')  # report days are São Paulo days

STATUS_FIELDS = ('updated', 'phase', 'error', 'price', 'trend', 'ut_side', 'desired',
                 'position', 'entry_block', 'paused', 'last_manual', 'usdc', 'next_margin',
                 'leverage', 'last_open', 'last_close')
TRADE_FIELDS = ('kind', 'time', 'long', 'price', 'size', 'margin', 'reason',
                'pnl_usdc', 'verified')
WRITE_ACTIONS = dict(manual_open='open', manual_close='close',
                     pause_bot='pause', stop_bot='stop', resume_bot='resume')

_PASSWORD_SCHEMA = dict(
    type='object',
    properties=dict(password=dict(
        type='string',
        description='Control password (same key as the report buttons). '
                    'Required: this tool moves real money.')),
    required=['password'], additionalProperties=False)
_NO_ARGS_SCHEMA = dict(type='object', properties={}, additionalProperties=False)

TOOLS = [
    dict(name='bot_status',
         description='Current bot status from its status file: phase, price, '
                     'trend/UT/desired signal, open position and stop, entry '
                     'block, paused flag, USDC balance, next margin, leverage, '
                     'last open/close. Read-only.',
         inputSchema=_NO_ARGS_SCHEMA,
         annotations=dict(readOnlyHint=True, openWorldHint=False)),
    dict(name='recent_trades',
         description='Most recent open/close entries from the bot state '
                     'history, newest first. Read-only.',
         inputSchema=dict(
             type='object',
             properties=dict(limit=dict(
                 type='integer', minimum=1, maximum=100, default=20,
                 description='How many entries to return (default 20, max 100).')),
             additionalProperties=False),
         annotations=dict(readOnlyHint=True, openWorldHint=False)),
    dict(name='signal_now',
         description='Latest signal fields from the status file (trend, '
                     'ut_side, desired, price, updated). Reads the file only; '
                     'never fetches the network. Read-only.',
         inputSchema=_NO_ARGS_SCHEMA,
         annotations=dict(readOnlyHint=True, openWorldHint=False)),
    dict(name='report_summary',
         description="Today's daily report summary from the archive directory "
                     '(summary.json / day file, São Paulo day), or '
                     '{available: false} when none has been generated yet. '
                     'Read-only.',
         inputSchema=_NO_ARGS_SCHEMA,
         annotations=dict(readOnlyHint=True, openWorldHint=False)),
    dict(name='manual_open',
         description='WARNING: moves real money. Use when the operator says "open". '
                     'Asks the bot to open a position at its next loop in '
                     'the current EMA trend direction (long if EMA long, '
                     'short if EMA short), sized max(50 USDC, 60% of free '
                     'USDC) at 10x isolated with the native stop; the bot '
                     'applies its own checks (flat only, EMA must have a '
                     'side) and the position then holds through UT bounces. '
                     'Overrides pause/stop as an explicit human action. '
                     'Requires the control password.',
         inputSchema=_PASSWORD_SCHEMA,
         annotations=dict(readOnlyHint=False, destructiveHint=True,
                          idempotentHint=False, openWorldHint=False)),
    dict(name='manual_close',
         description='WARNING: moves real money. Use when the operator says '
                     '"close". Closes the open position at the next loop; '
                     'the bot KEEPS trading afterwards (it may re-enter on '
                     'a later signal, after the manual-close entry block). '
                     'To also stop new entries, use stop_bot instead. '
                     'Requires the control password.',
         inputSchema=_PASSWORD_SCHEMA,
         annotations=dict(readOnlyHint=False, destructiveHint=True,
                          idempotentHint=False, openWorldHint=False)),
    dict(name='pause_bot',
         description='WARNING: affects real money trading. Use when the operator '
                     'says "pause". Blocks NEW entries until resume_bot; '
                     'an open position is KEPT and fully managed (stop, '
                     'breakeven/trailing, EMA reversal and bounce exits '
                     'still apply). To close the position too, use '
                     'stop_bot. Requires the control password.',
         inputSchema=_PASSWORD_SCHEMA,
         annotations=dict(readOnlyHint=False, destructiveHint=True,
                          idempotentHint=False, openWorldHint=False)),
    dict(name='stop_bot',
         description='WARNING: moves real money. Use when the operator says '
                     '"stop". Closes any open position at the next loop '
                     'AND pauses new entries until resume_bot (or an '
                     'explicit manual_open). This is the full stop: flat '
                     'and not trading. Requires the control password.',
         inputSchema=_PASSWORD_SCHEMA,
         annotations=dict(readOnlyHint=False, destructiveHint=True,
                          idempotentHint=False, openWorldHint=False)),
    dict(name='resume_bot',
         description='WARNING: affects real money trading. Use when the operator '
                     'says "resume" / "start again". Clears pause/stop, '
                     're-enabling automatic entries on the next signal. '
                     'Requires the control password.',
         inputSchema=_PASSWORD_SCHEMA,
         annotations=dict(readOnlyHint=False, destructiveHint=True,
                          idempotentHint=False, openWorldHint=False)),
]
TOOL_NAMES = {tool['name'] for tool in TOOLS}


def _rpc_result(request_id, result):
    return dict(jsonrpc='2.0', id=request_id, result=result)


def _rpc_error(request_id, code, message):
    return dict(jsonrpc='2.0', id=request_id, error=dict(code=code, message=message))


def _tool_result(result, is_error=False):
    return dict(content=[dict(type='text', text=json.dumps(result))],
                structuredContent=result, isError=is_error)


def _tool_error(message, **extra):
    return _tool_result(dict(ok=False, error=message, **extra), is_error=True)


class McpApp:
    """Core dispatch, testable without sockets.

    handle_rpc(headers, body) -> (http_status, payload_dict_or_None).
    headers is a mapping (names matched case-insensitively); body is bytes,
    str, or an already-parsed dict. clock is injectable for tests.
    """

    def __init__(self, status_file, state_file, control_file, archive_dir,
                 mcp_token, control_key, clock=time.time):
        if len(mcp_token or '') < MIN_TOKEN_LENGTH:
            raise ValueError(f'mcp token must be at least {MIN_TOKEN_LENGTH} characters')
        if len(control_key or '') < MIN_CONTROL_KEY_LENGTH:
            raise ValueError(
                f'control key must be at least {MIN_CONTROL_KEY_LENGTH} characters')
        self.status_file = Path(status_file)
        self.state_file = Path(state_file)
        self.control_file = Path(control_file)
        self.archive_dir = Path(archive_dir) if archive_dir else None
        self._token = mcp_token
        self._control_key = control_key
        self.clock = clock
        self._lock = threading.Lock()
        self._failures = []       # times of recent wrong passwords
        self._last_control = 0.0  # time of last accepted write command

    # -- auth ------------------------------------------------------------

    def _authorized(self, headers):
        given = ''
        for name, value in headers.items():
            if name.lower() == 'authorization':
                parts = str(value).split(None, 1)
                if len(parts) == 2 and parts[0].lower() == 'bearer':
                    given = parts[1].strip()
                break
        # Compare even when missing/malformed so the timing shape is uniform.
        return hmac.compare_digest(given.encode(), self._token.encode())

    # -- JSON-RPC dispatch -------------------------------------------------

    def handle_rpc(self, headers, body):
        request_id, parsed, parse_error = self._parse(body)
        if not self._authorized(headers):
            log.info('rpc unauthorized')
            return 401, _rpc_error(request_id, -32001, 'unauthorized: bearer token required')
        if parse_error:
            log.info('rpc parse error')
            return 400, _rpc_error(None, -32700, 'parse error: body is not valid JSON')
        if isinstance(parsed, list):
            log.info('rpc batch rejected')
            return 400, _rpc_error(None, -32600, 'batch requests are not supported')
        if not isinstance(parsed, dict) or parsed.get('jsonrpc') != '2.0' \
                or not isinstance(parsed.get('method'), str):
            return 400, _rpc_error(request_id, -32600, 'invalid JSON-RPC request')

        method = parsed['method']
        params = parsed.get('params') if isinstance(parsed.get('params'), dict) else {}
        if 'id' not in parsed:  # notification: no response body
            log.info('rpc notification %s', method)
            return 202, None
        request_id = parsed['id']

        if method == 'initialize':
            version = params.get('protocolVersion')
            result = dict(
                protocolVersion=version if isinstance(version, str) and version
                else PROTOCOL_VERSION,
                capabilities=dict(tools={}),
                serverInfo=dict(SERVER_INFO))
            log.info('rpc initialize')
            return 200, _rpc_result(request_id, result)
        if method == 'ping':
            return 200, _rpc_result(request_id, {})
        if method == 'tools/list':
            return 200, _rpc_result(request_id, dict(tools=TOOLS))
        if method == 'tools/call':
            return 200, _rpc_result(request_id, self._call_tool(params))
        log.info('rpc unknown method %s', method)
        return 200, _rpc_error(request_id, -32601, f'method not found: {method}')

    @staticmethod
    def _parse(body):
        """(best-effort id, parsed value, parse_failed) without executing anything."""
        if isinstance(body, (dict, list)):
            parsed = body
        else:
            try:
                parsed = json.loads(body.decode('utf-8') if isinstance(body, bytes) else body)
            except (ValueError, UnicodeDecodeError, AttributeError):
                return None, None, True
        request_id = parsed.get('id') if isinstance(parsed, dict) else None
        return request_id, parsed, False

    def _call_tool(self, params):
        name = params.get('name')
        arguments = params.get('arguments')
        if not isinstance(arguments, dict):
            arguments = {}
        if name not in TOOL_NAMES:
            log.info('tool unknown %r', name)
            return _tool_error(f'unknown tool: {name}')
        if name in WRITE_ACTIONS:
            return self._write_tool(name, arguments)
        result = getattr(self, '_tool_' + name)(arguments)
        log.info('tool %s %s', name, 'error' if result['isError'] else 'ok')
        return result

    # -- read tools ----------------------------------------------------------

    def _load_json_file(self, path, label):
        """(data, None) or (None, tool_error_result); never raises."""
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
        except FileNotFoundError:
            return None, _tool_error(f'{label} file not found: {path}')
        except (OSError, ValueError) as error:
            return None, _tool_error(f'{label} file unreadable: {error}')
        if not isinstance(data, dict):
            return None, _tool_error(f'{label} file does not contain a JSON object')
        return data, None

    @staticmethod
    def _stop_view(status):
        stop = status.get('stop')
        if not isinstance(stop, dict):
            stop = status.get('native_stop')
        if not isinstance(stop, dict):
            stop = {}
        return dict(trigger_price=stop.get('trigger_price', stop.get('price')),
                    phase=stop.get('phase'), best_price=stop.get('best_price'))

    def _tool_bot_status(self, arguments):
        status, error = self._load_json_file(self.status_file, 'status')
        if error:
            return error
        result = {field: status.get(field) for field in STATUS_FIELDS}
        result['paused'] = bool(status.get('paused', False))
        result['stop'] = self._stop_view(status)
        # Keep the documented field order: stop right after position.
        ordered = {}
        for field in STATUS_FIELDS:
            ordered[field] = result[field]
            if field == 'position':
                ordered['stop'] = result['stop']
        return _tool_result(ordered)

    def _tool_signal_now(self, arguments):
        status, error = self._load_json_file(self.status_file, 'status')
        if error:
            return error
        return _tool_result({field: status.get(field)
                             for field in ('trend', 'ut_side', 'desired', 'price', 'updated')})

    def _tool_recent_trades(self, arguments):
        limit = arguments.get('limit', 20)
        if isinstance(limit, bool) or not isinstance(limit, int):
            return _tool_error('limit must be an integer')
        limit = max(1, min(100, limit))
        state, error = self._load_json_file(self.state_file, 'state')
        if error:
            return error
        history = state.get('history')
        if not isinstance(history, list):
            history = []
        trades = [{field: entry.get(field) for field in TRADE_FIELDS}
                  for entry in reversed(history) if isinstance(entry, dict)][:limit]
        return _tool_result(dict(trades=trades, count=len(trades)))

    def _tool_report_summary(self, arguments):
        today = datetime.fromtimestamp(self.clock(), timezone.utc).astimezone(ZONE).date()
        result = dict(available=False, date=today.isoformat())
        if self.archive_dir is None or not self.archive_dir.is_dir():
            return _tool_result(result)
        # lighter_daily.py writes OUT/summary.json ({generated, today, now, days,
        # weeks}) and OUT/day/YYYY-MM-DD.json ({day, candles, events}); be
        # tolerant about which directory --archive-dir points at and about
        # dated summary variants.
        summary = self._read_optional(self.archive_dir / 'summary.json') \
            or self._read_optional(self.archive_dir / 'index.json')
        day = self._read_optional(self.archive_dir / 'day' / f'{today}.json') \
            or self._read_optional(self.archive_dir / f'{today}.json')
        if summary is None and day is None:
            for candidate in sorted(self.archive_dir.glob(f'*{today}*.json')):
                day = self._read_optional(candidate)
                if day is not None:
                    break
        if summary is None and day is None:
            return _tool_result(result)
        result['available'] = True
        if summary is not None:
            result['generated'] = summary.get('generated')
            result['current'] = summary.get('now')
            days = summary.get('days') if isinstance(summary.get('days'), list) else []
            row = next((d for d in days if isinstance(d, dict)
                        and d.get('day') == today.isoformat()), None)
            result['today'] = row
            if row is None and days:
                result['latest_day'] = days[-1]
            weeks = summary.get('weeks') if isinstance(summary.get('weeks'), list) else []
            result['week'] = weeks[-1] if weeks else None
        if day is not None:
            events = day.get('events') if isinstance(day.get('events'), list) else []
            candles = day.get('candles') if isinstance(day.get('candles'), list) else []
            result['day_events'] = events
            result['day_candles'] = len(candles)
        return _tool_result(result)

    @staticmethod
    def _read_optional(path):
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) else None

    # -- write tools -----------------------------------------------------------

    def _write_tool(self, name, arguments):
        password = arguments.get('password')
        if not isinstance(password, str) or not password:
            log.info('tool %s rejected: password missing', name)
            return _tool_error('password argument is required')
        action = WRITE_ACTIONS[name]
        with self._lock:
            now = self.clock()
            self._failures = [t for t in self._failures if now - t < LOCKOUT]
            if len(self._failures) >= MAX_FAILURES:
                wait = int(LOCKOUT - (now - self._failures[0])) + 1
                log.info('tool %s refused: locked out', name)
                return _tool_error(
                    f'write tools locked after {MAX_FAILURES} wrong passwords; '
                    f'retry in {wait} seconds', retry_after_seconds=wait)
            if not hmac.compare_digest(password.encode(), self._control_key.encode()):
                self._failures.append(now)
                log.info('tool %s rejected: wrong password', name)
                return _tool_error('wrong password')
            if now - self._last_control < CONTROL_COOLDOWN:
                wait = int(CONTROL_COOLDOWN - (now - self._last_control)) + 1
                log.info('tool %s refused: cooldown', name)
                return _tool_error(
                    f'one write command per {CONTROL_COOLDOWN} seconds; '
                    f'retry in {wait} seconds', retry_after_seconds=wait)
            command = dict(id=uuid.uuid4().hex, action=action, time=now)
            try:
                self._write_control(command)
            except OSError as error:
                log.info('tool %s failed: control file unwritable', name)
                return _tool_error(f'could not write control file: {error}')
            self._last_control = now
        log.info('tool %s accepted action=%s', name, action)
        return _tool_result(dict(ok=True, action=action, id=command['id']))

    def _write_control(self, command):
        # Atomic replace, same shape report_refresh.py writes; unique temp
        # name so concurrent writers (report endpoint, threads) cannot clash.
        temp = self.control_file.with_name(
            f'.{self.control_file.name}.{uuid.uuid4().hex}.tmp')
        try:
            temp.write_text(json.dumps(command), encoding='ascii')
            os.chmod(temp, 0o644)
            temp.replace(self.control_file)
        except BaseException:
            temp.unlink(missing_ok=True)
            raise


class Handler(BaseHTTPRequestHandler):
    server_version = 'perpbtclighter-mcp/1.0.0'

    def _reply(self, code, payload=None, headers=()):
        body = b'' if payload is None else json.dumps(payload).encode()
        self.send_response(code)
        self.send_header('Cache-Control', 'no-store')
        if payload is not None:
            self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        for name, value in headers:
            self.send_header(name, value)
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(body)

    def do_POST(self):
        if self.path.split('?', 1)[0] != '/mcp':
            return self._reply(404, _rpc_error(None, -32601, 'not found: POST /mcp only'))
        try:
            length = int(self.headers.get('Content-Length', '0'))
        except ValueError:
            length = -1
        if length < 0 or length > MAX_BODY:
            return self._reply(413, _rpc_error(None, -32600, 'request body too large'))
        body = self.rfile.read(length) if length else b''
        status, payload = self.server.app.handle_rpc(dict(self.headers.items()), body)
        headers = [('WWW-Authenticate', 'Bearer')] if status == 401 else []
        log.info('POST /mcp -> %d', status)
        self._reply(status, payload, headers)

    def _method_not_allowed(self):
        if self.path.split('?', 1)[0] == '/mcp':
            self._reply(405, _rpc_error(None, -32601, 'method not allowed: POST /mcp only'),
                        [('Allow', 'POST')])
        else:
            self._reply(404, _rpc_error(None, -32601, 'not found: POST /mcp only'))

    do_GET = do_PUT = do_DELETE = do_PATCH = do_HEAD = _method_not_allowed

    def log_message(self, fmt, *args):
        pass  # explicit, sanitized logging above; never log headers or bodies


def resolve_secret_file(explicit, credential_name):
    """Explicit path wins; else $CREDENTIALS_DIRECTORY/<name> (systemd)."""
    if explicit:
        return Path(explicit)
    directory = os.environ.get('CREDENTIALS_DIRECTORY')
    return Path(directory) / credential_name if directory else None


def read_secret(path, label, minimum):
    """Read a secret file or fail closed (SystemExit); never echoes the value."""
    if path is None:
        raise SystemExit(f'{label} file not given and no systemd credential available; '
                         'refusing to start (fail closed)')
    try:
        value = path.read_text(encoding='utf-8').strip()
    except OSError as error:
        raise SystemExit(f'cannot read {label} file {path}: {error.strerror or error}')
    if len(value) < minimum:
        raise SystemExit(f'{label} must be at least {minimum} characters; refusing to start')
    return value


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8793)
    parser.add_argument('--status-file', default='lighter-status.json')
    parser.add_argument('--state-file', default='lighter-state.json')
    parser.add_argument('--control-file', default='control.json')
    parser.add_argument('--archive-dir',
                        help='Daily report data dir (summary.json / day/); '
                             'report_summary is unavailable when unset')
    parser.add_argument('--mcp-token-file',
                        help='File holding the bearer token (>= 32 chars); '
                             'defaults to $CREDENTIALS_DIRECTORY/mcp-token')
    parser.add_argument('--control-key-file',
                        help='File holding the control password (same key as the '
                             'report buttons, e.g. /etc/btclighter/control-key); '
                             'defaults to $CREDENTIALS_DIRECTORY/control-key. '
                             'Required: startup fails without it, there is no '
                             'read-only fallback.')
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(message)s')
    token = read_secret(resolve_secret_file(args.mcp_token_file, 'mcp-token'),
                        'mcp token', MIN_TOKEN_LENGTH)
    control_key = read_secret(resolve_secret_file(args.control_key_file, 'control-key'),
                              'control key', MIN_CONTROL_KEY_LENGTH)
    app = McpApp(args.status_file, args.state_file, args.control_file,
                 args.archive_dir, token, control_key)
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    server.daemon_threads = True
    server.app = app
    print(f'mcp listening on {args.host}:{args.port} (POST /mcp)', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == '__main__':
    main()
