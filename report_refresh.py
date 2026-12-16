"""Tiny local endpoint behind the report's buttons.

POST /refresh touches a request file; a systemd .path unit watching that file starts the
same data job the 30-minute timer runs.

POST /control (only with --control-file and --control-key-file) records a manual "open",
"close", "pause", "resume" or "stop" (close + pause) command for the bot, which reads it on its next loop and applies
its own checks. It
needs the control key in the X-Control-Key header (compared in constant time); five wrong keys
lock it for 15 minutes, and it accepts one command every 15 seconds.

This process signs nothing and holds no wallet secret; it listens on loopback only (nginx
forwards the page's POSTs) and refuses requests started from another site.
"""
import argparse
import hmac
import json
import os
import secrets
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

# Loopback port for the report endpoint (pick another if it clashes on your host).
DEFAULT_PORT = 8792
ACTIONS = ('open', 'close', 'pause', 'resume', 'stop')
COOLDOWN = 60
CONTROL_COOLDOWN = 15
MAX_FAILURES, LOCKOUT = 5, 15 * 60


class Handler(BaseHTTPRequestHandler):
    request_file: Path
    control_file = None
    control_key = None
    failures = []          # times of recent wrong keys (class-wide, single-threaded server)
    last_control = 0.0

    def reply(self, code, body=b'', headers=()):
        self.send_response(code)
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Type', 'text/plain; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        for name, value in headers:
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        # Browsers send this header: refuse requests started from another site.
        if self.headers.get('Sec-Fetch-Site', 'same-origin') not in ('same-origin', 'none'):
            return self.reply(403)
        if self.path == '/refresh':
            return self.refresh()
        if self.path == '/control' and self.control_file and self.control_key:
            return self.control()
        return self.reply(404)

    def refresh(self):
        try:
            age = time.time() - self.request_file.stat().st_mtime
        except FileNotFoundError:
            age = COOLDOWN
        if age < COOLDOWN:
            wait = int(COOLDOWN - age) + 1
            return self.reply(429, b'busy\n', [('Retry-After', str(wait))])
        self.request_file.write_text(f'{time.time():.0f}\n', encoding='ascii')
        return self.reply(202, b'started\n')

    def control(self):
        now = time.time()
        cls = type(self)
        cls.failures = [t for t in cls.failures if now - t < LOCKOUT]
        if len(cls.failures) >= MAX_FAILURES:
            wait = int(LOCKOUT - (now - cls.failures[0])) + 1
            return self.reply(423, b'locked\n', [('Retry-After', str(wait))])
        given = self.headers.get('X-Control-Key', '')
        if not hmac.compare_digest(given.encode(), self.control_key.encode()):
            cls.failures.append(now)
            return self.reply(401, b'wrong key\n')
        try:
            length = int(self.headers.get('Content-Length', '0'))
            body = json.loads(self.rfile.read(min(length, 256)) or b'{}')
        except ValueError:
            return self.reply(400, b'bad request\n')
        action = body.get('action') if isinstance(body, dict) else None
        if action not in ACTIONS:
            return self.reply(400, b'bad action\n')
        if now - cls.last_control < CONTROL_COOLDOWN:
            wait = int(CONTROL_COOLDOWN - (now - cls.last_control)) + 1
            return self.reply(429, b'busy\n', [('Retry-After', str(wait))])
        cls.last_control = now
        temp = self.control_file.with_name(self.control_file.name + '.tmp')
        temp.write_text(json.dumps(dict(id=secrets.token_hex(8), action=action, time=now)), encoding='ascii')
        os.chmod(temp, 0o644)
        temp.replace(self.control_file)
        print(f'manual {action} accepted', flush=True)
        return self.reply(202, b'accepted\n')

    def do_GET(self):
        self.reply(405, headers=[('Allow', 'POST')])

    def log_message(self, fmt, *args):
        print(fmt % args, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--port', type=int, default=DEFAULT_PORT)
    parser.add_argument('--request-file', required=True)
    parser.add_argument('--control-file', help='Where manual open/close/pause/resume/stop commands are written (off when unset)')
    parser.add_argument('--control-key-file', help='File holding the control key (e.g. a systemd credential)')
    args = parser.parse_args()
    Handler.request_file = Path(args.request_file)
    if args.control_file and args.control_key_file:
        key = Path(args.control_key_file).read_text(encoding='utf-8').strip()
        if len(key) < 16:
            raise SystemExit('control key must be at least 16 characters')
        Handler.control_file, Handler.control_key = Path(args.control_file), key
    HTTPServer(('127.0.0.1', args.port), Handler).serve_forever()


if __name__ == '__main__':
    main()
