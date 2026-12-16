import json
import sys
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from http.server import HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import report_refresh  # noqa: E402


class RefreshEndpointTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.request_file = Path(self.temp.name) / 'request'
        self.control_file = Path(self.temp.name) / 'control.json'
        self.handler = type('H', (report_refresh.Handler,), {'request_file': self.request_file,
                                                             'control_file': self.control_file,
                                                             'control_key': 'k' * 20, 'failures': [],
                                                             'last_control': 0.0})
        self.server = HTTPServer(('127.0.0.1', 0), self.handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.temp.cleanup()

    def call(self, method, path='/refresh', headers=None, body=None):
        conn = HTTPConnection('127.0.0.1', self.server.server_address[1], timeout=5)
        conn.request(method, path, body=body, headers=headers or {})
        response = conn.getresponse()
        response.read()
        conn.close()
        return response

    def test_post_touches_request_file_then_cools_down(self):
        self.assertEqual(self.call('POST').status, 202)
        self.assertTrue(self.request_file.exists())
        busy = self.call('POST')
        self.assertEqual(busy.status, 429)
        self.assertGreater(int(busy.getheader('Retry-After')), 0)

    def test_get_other_paths_and_cross_site_are_refused(self):
        self.assertEqual(self.call('GET').status, 405)
        self.assertEqual(self.call('POST', '/other').status, 404)
        self.assertEqual(self.call('POST', headers={'Sec-Fetch-Site': 'cross-site'}).status, 403)
        self.assertFalse(self.request_file.exists())

    def control(self, action='close', key='k' * 20):
        return self.call('POST', '/control', {'X-Control-Key': key, 'Content-Type': 'application/json'},
                         json.dumps(dict(action=action)))

    def test_control_writes_a_command_with_the_right_key(self):
        self.assertEqual(self.control('open').status, 202)
        cmd = json.loads(self.control_file.read_text())
        self.assertEqual(cmd['action'], 'open')
        self.assertTrue(cmd['id'])
        self.assertEqual(self.control('close').status, 429)              # one command per 15 s

    def test_control_accepts_pause_and_resume(self):
        self.assertEqual(report_refresh.ACTIONS, ('open', 'close', 'pause', 'resume', 'stop'))
        self.assertEqual(report_refresh.DEFAULT_PORT, 8792)              # documented default port
        for action in ('pause', 'resume', 'stop'):
            self.handler.last_control = 0.0                              # skip the 15 s cooldown
            self.assertEqual(self.control(action).status, 202)
            cmd = json.loads(self.control_file.read_text())
            self.assertEqual(cmd['action'], action)
            self.assertTrue(cmd['id'])
            self.assertIn('time', cmd)

    def test_control_rejects_wrong_key_bad_action_and_locks_out(self):
        self.assertEqual(self.control('sell').status, 400)
        self.assertEqual(self.control('pause-now').status, 400)
        for _ in range(5):
            self.assertEqual(self.control(key='wrong-key-wrong-key').status, 401)
        self.assertEqual(self.control().status, 423)                     # locked even with the right key
        self.assertEqual(self.control('pause').status, 423)              # pause/resume locked too
        self.assertFalse(self.control_file.exists())


if __name__ == '__main__':
    unittest.main()
