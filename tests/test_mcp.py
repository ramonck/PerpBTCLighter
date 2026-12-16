"""Offline tests for mcp_server: in-process dispatch plus one loopback socket
test on an ephemeral port. No external network, no real secrets."""
import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import datetime
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

import mcp_server
from mcp_server import Handler, McpApp

TOKEN = 'test-token-' + 'x' * 32
PASSWORD = 'correct horse battery staple'
NOW = datetime(2026, 12, 16, 15, 0, tzinfo=ZoneInfo('America/Sao_Paulo'))
TODAY = '2026-12-16'

STATUS = dict(updated='2026-12-16T15:00:00-03:00', phase='holding', error=None,
              price=97000.5, trend=1, ut_side=1, desired=1,
              position=dict(long=True, size=0.01, entry=96000.0),
              stop=dict(trigger_price=95040.0, phase='breakeven', best_price=97500.0),
              entry_block=None, paused=False, usdc=123.45, next_margin=None,
              leverage=10, last_open=dict(time='t1', long=True), last_close=None,
              secret_internal_field='must not leak into bot_status')
HISTORY = [dict(kind='open' if i % 2 == 0 else 'close', time=f't{i}', long=True,
                price=90000 + i, size=0.01, margin=50.0, reason='signal',
                pnl_usdc=float(i) if i % 2 else None, verified=True)
           for i in range(30)]


class FakeClock:
    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class McpTestCase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        root = Path(self.dir.name)
        self.status_file = root / 'lighter-status.json'
        self.state_file = root / 'lighter-state.json'
        self.control_file = root / 'control.json'
        self.archive_dir = root / 'archive'
        self.status_file.write_text(json.dumps(STATUS))
        self.state_file.write_text(json.dumps(dict(history=HISTORY)))
        self.clock = FakeClock(NOW.timestamp())
        self.app = McpApp(self.status_file, self.state_file, self.control_file,
                          self.archive_dir, TOKEN, PASSWORD, clock=self.clock)

    def rpc(self, method, params=None, token=TOKEN, request_id=1, headers=None):
        if headers is None:
            headers = {} if token is None else {'Authorization': f'Bearer {token}'}
        body = dict(jsonrpc='2.0', method=method, params=params or {})
        if request_id is not None:
            body['id'] = request_id
        return self.app.handle_rpc(headers, json.dumps(body).encode())

    def call(self, name, arguments=None, token=TOKEN):
        status, payload = self.rpc('tools/call',
                                   dict(name=name, arguments=arguments or {}), token=token)
        self.assertEqual(status, 200, payload)
        return payload['result']

    def structured(self, name, arguments=None, token=TOKEN):
        result = self.call(name, arguments, token=token)
        # content text and structuredContent must agree
        self.assertEqual(json.loads(result['content'][0]['text']),
                         result['structuredContent'])
        self.assertEqual(result['content'][0]['type'], 'text')
        return result


class ProtocolTests(McpTestCase):
    def test_initialize_echoes_client_protocol_version(self):
        status, payload = self.rpc('initialize', dict(protocolVersion='2025-03-26'))
        self.assertEqual(status, 200)
        result = payload['result']
        self.assertEqual(result['protocolVersion'], '2025-03-26')
        self.assertEqual(result['capabilities'], {'tools': {}})
        self.assertEqual(result['serverInfo'],
                         {'name': 'perpbtclighter', 'version': '1.0.0'})
        self.assertEqual(payload['id'], 1)

    def test_initialize_defaults_protocol_version(self):
        _, payload = self.rpc('initialize', {})
        self.assertEqual(payload['result']['protocolVersion'], '2025-03-26')

    def test_initialized_notification_is_202_no_body(self):
        status, payload = self.rpc('notifications/initialized', request_id=None)
        self.assertEqual((status, payload), (202, None))

    def test_ping(self):
        status, payload = self.rpc('ping')
        self.assertEqual((status, payload['result']), (200, {}))

    def test_tools_list_shape_and_schemas(self):
        _, payload = self.rpc('tools/list')
        tools = {tool['name']: tool for tool in payload['result']['tools']}
        self.assertEqual(set(tools), {'bot_status', 'recent_trades', 'signal_now',
                                      'report_summary', 'manual_open', 'manual_close',
                                      'pause_bot', 'stop_bot', 'resume_bot'})
        for name in ('manual_open', 'manual_close', 'pause_bot', 'stop_bot', 'resume_bot'):
            schema = tools[name]['inputSchema']
            self.assertEqual(schema['required'], ['password'])
            self.assertEqual(schema['properties']['password']['type'], 'string')
            self.assertIn('real money', tools[name]['description'])
            self.assertIn('password', tools[name]['description'].lower())
        limit = tools['recent_trades']['inputSchema']['properties']['limit']
        self.assertEqual((limit['type'], limit['default'], limit['maximum']),
                         ('integer', 20, 100))

    def test_batch_array_rejected_cleanly(self):
        headers = {'Authorization': f'Bearer {TOKEN}'}
        body = json.dumps([dict(jsonrpc='2.0', id=1, method='ping')]).encode()
        status, payload = self.app.handle_rpc(headers, body)
        self.assertEqual(status, 400)
        self.assertIn('error', payload)

    def test_unknown_method_and_tool_and_bad_json(self):
        _, payload = self.rpc('resources/list')
        self.assertEqual(payload['error']['code'], -32601)
        self.assertTrue(self.call('nope')['isError'])
        headers = {'Authorization': f'Bearer {TOKEN}'}
        status, payload = self.app.handle_rpc(headers, b'{not json')
        self.assertEqual((status, payload['error']['code']), (400, -32700))


class AuthTests(McpTestCase):
    def test_read_tool_without_token_is_401(self):
        status, payload = self.rpc('tools/call', dict(name='bot_status', arguments={}),
                                   token=None)
        self.assertEqual(status, 401)
        self.assertIn('error', payload)

    def test_read_tool_with_wrong_token_is_401(self):
        status, _ = self.rpc('tools/call', dict(name='bot_status', arguments={}),
                             token='wrong-' + 'y' * 32)
        self.assertEqual(status, 401)

    def test_initialize_and_list_also_require_token(self):
        for method in ('initialize', 'tools/list', 'ping'):
            status, _ = self.rpc(method, token=None)
            self.assertEqual(status, 401, method)

    def test_unauthorized_write_executes_nothing(self):
        status, _ = self.rpc('tools/call',
                             dict(name='manual_close', arguments=dict(password=PASSWORD)),
                             token=None)
        self.assertEqual(status, 401)
        self.assertFalse(self.control_file.exists())

    def test_bearer_scheme_and_header_name_case_insensitive(self):
        status, _ = self.rpc('ping', headers={'authorization': f'bearer {TOKEN}'})
        self.assertEqual(status, 200)

    def test_short_secrets_refused_at_construction(self):
        with self.assertRaises(ValueError):
            McpApp('s', 'st', 'c', None, 'short', PASSWORD)
        with self.assertRaises(ValueError):
            McpApp('s', 'st', 'c', None, TOKEN, 'short')


class ReadToolTests(McpTestCase):
    def test_bot_status_returns_fixture_subset(self):
        result = self.structured('bot_status')
        self.assertFalse(result['isError'])
        data = result['structuredContent']
        self.assertEqual(data['phase'], 'holding')
        self.assertEqual(data['price'], 97000.5)
        self.assertEqual(data['stop'], dict(trigger_price=95040.0, phase='breakeven',
                                            best_price=97500.0))
        self.assertEqual(data['usdc'], 123.45)
        self.assertFalse(data['paused'])
        self.assertNotIn('secret_internal_field', data)

    def test_bot_status_missing_file_is_error_not_crash(self):
        self.status_file.unlink()
        result = self.structured('bot_status')
        self.assertTrue(result['isError'])
        self.assertIn('not found', result['structuredContent']['error'])

    def test_signal_now(self):
        data = self.structured('signal_now')['structuredContent']
        self.assertEqual(data, dict(trend=1, ut_side=1, desired=1, price=97000.5,
                                    updated=STATUS['updated']))

    def test_recent_trades_default_limit_newest_first(self):
        data = self.structured('recent_trades')['structuredContent']
        self.assertEqual(data['count'], 20)
        self.assertEqual(data['trades'][0]['time'], 't29')
        self.assertEqual(data['trades'][-1]['time'], 't10')

    def test_recent_trades_limit_and_clamp(self):
        data = self.structured('recent_trades', dict(limit=3))['structuredContent']
        self.assertEqual([t['time'] for t in data['trades']], ['t29', 't28', 't27'])
        data = self.structured('recent_trades', dict(limit=500))['structuredContent']
        self.assertEqual(data['count'], 30)  # clamped to 100, only 30 exist
        self.assertTrue(self.call('recent_trades', dict(limit='3'))['isError'])

    def test_report_summary_unavailable(self):
        data = self.structured('report_summary')['structuredContent']
        self.assertEqual(data, dict(available=False, date=TODAY))

    def test_report_summary_from_summary_and_day_files(self):
        (self.archive_dir / 'day').mkdir(parents=True)
        row = dict(day=TODAY, pnl=12.5, opens=2, closes=1)
        (self.archive_dir / 'summary.json').write_text(json.dumps(dict(
            generated='2026-12-16T15:00:00-03:00', today=TODAY, now=dict(phase='holding'),
            days=[dict(day='2026-12-15', pnl=1.0), row], weeks=[dict(start='2026-12-14')])))
        (self.archive_dir / 'day' / f'{TODAY}.json').write_text(json.dumps(dict(
            day=TODAY, candles=[dict(t=1), dict(t=2)],
            events=[dict(kind='open', t='x')])))
        data = self.structured('report_summary')['structuredContent']
        self.assertTrue(data['available'])
        self.assertEqual(data['today'], row)
        self.assertEqual(data['current'], dict(phase='holding'))
        self.assertEqual(data['day_candles'], 2)
        self.assertEqual(data['day_events'], [dict(kind='open', t='x')])


class WriteToolTests(McpTestCase):
    def test_correct_password_writes_control_json(self):
        result = self.structured('manual_open', dict(password=PASSWORD))
        self.assertFalse(result['isError'])
        data = result['structuredContent']
        self.assertEqual((data['ok'], data['action']), (True, 'open'))
        command = json.loads(self.control_file.read_text())
        self.assertEqual(command['action'], 'open')
        self.assertEqual(command['id'], data['id'])
        self.assertEqual(len(command['id']), 32)  # uuid4 hex
        int(command['id'], 16)
        self.assertEqual(command['time'], self.clock.now)

    def test_wrong_password_rejected_and_writes_nothing(self):
        result = self.structured('manual_close', dict(password='nope-nope-nope'))
        self.assertTrue(result['isError'])
        self.assertFalse(self.control_file.exists())

    def test_missing_password_rejected_without_lockout(self):
        for _ in range(6):
            self.assertTrue(self.call('manual_close', {})['isError'])
        self.assertFalse(self.call('manual_close', dict(password=PASSWORD))['isError'])

    def test_lockout_after_five_wrong_passwords(self):
        for _ in range(5):
            self.assertTrue(self.call('pause_bot', dict(password='wrong'))['isError'])
        # Even the correct password is refused during the lock.
        result = self.structured('pause_bot', dict(password=PASSWORD))
        self.assertTrue(result['isError'])
        self.assertGreater(result['structuredContent']['retry_after_seconds'], 0)
        self.assertFalse(self.control_file.exists())
        # After 15 minutes the lock expires.
        self.clock.advance(15 * 60 + 1)
        self.assertFalse(self.call('pause_bot', dict(password=PASSWORD))['isError'])

    def test_cooldown_refuses_second_write(self):
        self.assertFalse(self.call('manual_open', dict(password=PASSWORD))['isError'])
        result = self.structured('manual_close', dict(password=PASSWORD))
        self.assertTrue(result['isError'])
        self.assertGreater(result['structuredContent']['retry_after_seconds'], 0)
        self.assertEqual(json.loads(self.control_file.read_text())['action'], 'open')
        self.clock.advance(16)
        self.assertFalse(self.call('manual_close', dict(password=PASSWORD))['isError'])
        self.assertEqual(json.loads(self.control_file.read_text())['action'], 'close')

    def test_stop_action(self):
        self.assertFalse(self.call('stop_bot', dict(password=PASSWORD))['isError'])
        self.assertEqual(json.loads(self.control_file.read_text())['action'], 'stop')

    def test_pause_and_resume_actions(self):
        self.assertFalse(self.call('pause_bot', dict(password=PASSWORD))['isError'])
        self.assertEqual(json.loads(self.control_file.read_text())['action'], 'pause')
        self.clock.advance(16)
        self.assertFalse(self.call('resume_bot', dict(password=PASSWORD))['isError'])
        self.assertEqual(json.loads(self.control_file.read_text())['action'], 'resume')


class StartupTests(unittest.TestCase):
    def test_read_secret_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            short = Path(tmp) / 'token'
            short.write_text('short')
            with self.assertRaises(SystemExit):
                mcp_server.read_secret(short, 'mcp token', 32)
            with self.assertRaises(SystemExit):
                mcp_server.read_secret(Path(tmp) / 'missing', 'mcp token', 32)
            with self.assertRaises(SystemExit):
                mcp_server.read_secret(None, 'mcp token', 32)
            good = Path(tmp) / 'good'
            good.write_text('  ' + TOKEN + '\n')
            self.assertEqual(mcp_server.read_secret(good, 'mcp token', 32), TOKEN)

    def test_systemd_credentials_directory_fallback(self):
        with mock.patch.dict(os.environ, {'CREDENTIALS_DIRECTORY': '/run/creds'}):
            self.assertEqual(mcp_server.resolve_secret_file(None, 'mcp-token'),
                             Path('/run/creds/mcp-token'))
            self.assertEqual(mcp_server.resolve_secret_file(None, 'control-key'),
                             Path('/run/creds/control-key'))
            self.assertEqual(mcp_server.resolve_secret_file('/etc/x', 'mcp-token'),
                             Path('/etc/x'))


class HttpTests(McpTestCase):
    def test_loopback_http_get_405_and_post_round_trip(self):
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        server.app = self.app
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base = f'http://127.0.0.1:{server.server_address[1]}'

        with self.assertRaises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(base + '/mcp', timeout=5)
        self.assertEqual(caught.exception.code, 405)

        request = urllib.request.Request(
            base + '/mcp', method='POST',
            data=json.dumps(dict(jsonrpc='2.0', id=7, method='tools/list')).encode(),
            headers={'Authorization': f'Bearer {TOKEN}',
                     'Content-Type': 'application/json'})
        with urllib.request.urlopen(request, timeout=5) as response:
            payload = json.loads(response.read())
        self.assertEqual(payload['id'], 7)
        self.assertEqual(len(payload['result']['tools']), 9)

        request = urllib.request.Request(
            base + '/mcp', method='POST',
            data=json.dumps(dict(jsonrpc='2.0', id=8, method='ping')).encode())
        with self.assertRaises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(request, timeout=5)
        self.assertEqual(caught.exception.code, 401)


if __name__ == '__main__':
    unittest.main()
