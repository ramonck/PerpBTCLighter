import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import lighter_daily  # noqa: E402
from lighter_signals import Candle, STEP  # noqa: E402

NOW = datetime(2026, 12, 14, 15, 10, tzinfo=timezone.utc)          # 12:10 in São Paulo
CUTOFF = int(NOW.timestamp() * 1000) // STEP * STEP

HISTORY = [
    dict(kind='open', time='2026-12-12T06:02:42+00:00', long=True, price=42123.5,
         size=0.007, margin=30.0, reason='EMA signal'),
    dict(kind='close', time='2026-12-14T09:37:05+00:00', long=True, price=41567.25,
         size=0.007, margin=30.0, reason='Stop loss', pnl_usdc=-3.89, verified=True),
    dict(kind='open', time='2026-12-14T14:07:09+00:00', long=False, price=42068.0,
         size=0.0023, margin=10.0, reason='EMA signal'),
    # 02:30Z on the 14th is still 23:30 on the 13th in São Paulo (UTC-3): a close then
    # belongs to the 13th, and there is no gas top-up bookkeeping on Lighter.
    dict(kind='close', time='2026-12-14T02:30:00+00:00', long=False, price=41900.0,
         size=0.0023, margin=10.0, reason='EMA reversal', pnl_usdc=1.25, verified=True),
]
STATUS = dict(updated='2026-12-14T15:09:58+00:00', phase='Holding existing position; stop remains active',
              error=None, bot='perpbtclighter', trend=-1, ut_side=-1, desired=-1, entry_block=None,
              price=42100.0, usdc=163.99, margin=10.0, margin_pct=None, next_margin=10.0,
              leverage=10.0, stop_bps=100, breakeven_bps=100, trail_bps=50, paused=False,
              position=dict(long=False, size=0.0023, entry_price=42068.0, margin=10.0),
              stop=dict(order_index=7, trigger_price=42488.68, phase='initial', best_price=42010.0),
              history=HISTORY[-2:], last_open=HISTORY[2], last_close=HISTORY[1], reversal=None)


def candles(count):
    first = CUTOFF - (count - 1) * STEP
    return [Candle(first + i * STEP, 42000.0, 42100.0, 41900.0, 42000.0 + (i % 7) * 10, 100.0)
            for i in range(count)]


def fake_signal(window, ut_side=0):
    """Short until 11:00 São Paulo (14:00Z) on the 14th, long after; actions mark the flip."""
    t = window[-1].time
    flip = int(datetime(2026, 12, 14, 14, 0, tzinfo=timezone.utc).timestamp() * 1000)
    side = 1 if t >= flip else -1
    return SimpleNamespace(side=side, action='FS / AL' if t == flip else '', allow_open=True,
                           ut_side=ut_side or side)


class DailyDataTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.archive = Path(self.temp.name) / 'archive'
        self.out = Path(self.temp.name) / 'out'

    def tearDown(self):
        self.temp.cleanup()

    def build(self, status=STATUS, history=HISTORY, **kw):
        with patch.object(lighter_daily, 'bot_signal', side_effect=fake_signal):
            return lighter_daily.build(status, dict(history=history), self.archive, self.out,
                                       candles=kw.get('candles', candles(1200)),
                                       now=kw.get('now', NOW))

    def read(self, name):
        return json.loads((self.out / name).read_text(encoding='utf-8'))

    def test_days_are_grouped_in_sao_paulo_time_with_verified_pnl(self):
        self.build()
        summary = self.read('summary.json')
        days = {d['day']: d for d in summary['days']}
        self.assertEqual(summary['today'], '2026-12-14')
        self.assertEqual(list(days)[0], '2026-12-07')             # 7-day signal backfill sets the first day
        self.assertEqual(days['2026-12-14']['pnl'], -3.89)
        self.assertEqual(days['2026-12-14']['closes'], 1)
        self.assertEqual(days['2026-12-14']['opens'], 1)
        self.assertEqual(days['2026-12-14']['fees'], 0.0)         # Lighter fees are zero
        self.assertEqual(days['2026-12-13']['pnl'], 1.25)         # 02:30Z is 23:30 on the 13th in São Paulo
        self.assertEqual(days['2026-12-12']['opens'], 1)
        self.assertEqual(days['2026-12-14']['cumulative'], -2.64)
        self.assertEqual(days['2026-12-14']['flips'], 1)
        self.assertEqual(days['2026-12-14']['end_side'], 1)
        self.assertEqual(days['2026-12-13']['end_side'], -1)
        self.assertNotIn('gas', days['2026-12-14'])
        self.assertNotIn('net_usd', days['2026-12-14'])
        self.assertNotIn('costs_tracked_from', summary)

    def test_day_file_has_candles_events_and_page_units(self):
        self.build()
        day = self.read('day/2026-12-14.json')
        self.assertEqual(len(day['candles']), 49)                   # closes at 00:00 .. 12:00 São Paulo
        flip = [c for c in day['candles'] if c['action']]
        self.assertEqual(len(flip), 1)
        self.assertEqual(flip[0]['desired'], 1)
        close = next(e for e in day['events'] if e['kind'] == 'close')
        self.assertEqual(close['price'], 41567.25)
        self.assertEqual(close['pnl'], -3.89)
        self.assertEqual(close['size'], 0.007)
        self.assertEqual(close['fee'], 0.0)
        self.assertTrue(close['verified'])
        self.assertEqual(close['t'], '2026-12-14T06:37:05-03:00')
        opened = next(e for e in day['events'] if e['kind'] == 'open')
        self.assertEqual((opened['long'], opened['margin'], opened['size']), (False, 10.0, 0.0023))

    def test_current_position_stop_and_unrealized(self):
        self.build()
        now = self.read('summary.json')['now']
        self.assertEqual(now['position'],
                         dict(long=False, size=0.0023, margin=10.0, leverage=10.0, entry=42068.0))
        self.assertAlmostEqual(now['unrealized'], 0.0023 * (42100.0 - 42068.0) * -1)
        self.assertAlmostEqual(now['estimate'], now['unrealized'])   # zero fees: no fee adjustment
        self.assertEqual(now['open_fee'], 0.0)
        self.assertEqual(now['stop'], 42488.68)
        self.assertEqual(now['stop_phase'], 'initial')
        self.assertEqual(now['stop_best_price'], 42010.0)
        self.assertEqual(now['usdc'], 163.99)
        self.assertEqual(now['next_margin'], 10.0)
        self.assertEqual((now['trend'], now['ut_side'], now['desired']), (-1, -1, -1))
        self.assertFalse(now['paused'])

    def test_current_tolerates_old_and_missing_fields(self):
        self.build(status=dict(updated='2026-12-14T15:09:58+00:00', phase='Paused', paused=True,
                               entry_block=dict(side=1, reason='stop'),
                               stop=dict(order_index=3, trigger_price=43000.0, phase='trailing',
                                         best_price=43500.0)),
                   history=[], candles=[])
        now = self.read('summary.json')['now']
        self.assertTrue(now['paused'])
        self.assertEqual(now['entry_block'], dict(side=1, reason='stop'))
        self.assertIsNone(now['position'])
        self.assertIsNone(now['price'])
        self.assertIsNone(now['usdc'])
        self.assertIsNone(now['stop'])                # no position: not shown as an active stop
        self.assertEqual(now['stop_phase'], 'trailing')
        self.assertEqual(now['stop_best_price'], 43500.0)
        self.assertIsNone(lighter_daily.current(None))
        self.assertIsNone(lighter_daily.current({}))

    def test_second_run_only_adds_new_candles_and_keeps_old_day_files(self):
        self.build()
        old = self.out / 'day' / '2026-12-10.json'
        old.write_text('{"day":"2026-12-10","candles":[],"events":[],"kept":true}', encoding='utf-8')
        calls = []
        with patch.object(lighter_daily, 'bot_signal',
                          side_effect=lambda w, ut=0: calls.append(1) or fake_signal(w, ut)):
            lighter_daily.build(STATUS, dict(history=HISTORY), self.archive, self.out,
                                candles=candles(1202), now=NOW)
        self.assertEqual(len(calls), 0)                             # same closed candles: nothing recomputed
        self.assertTrue(json.loads(old.read_text())['kept'])        # old day not rewritten

    def test_unverified_close_has_no_pnl(self):
        rows = [dict(HISTORY[1], verified=False, pnl_usdc=None),
                dict(HISTORY[3], verified=True, pnl_usdc=None)]    # verified flag alone is not enough
        self.build(history=rows, candles=[])
        days = {d['day']: d for d in self.read('summary.json')['days']}
        self.assertEqual((days['2026-12-14']['pnl'], days['2026-12-14']['closes'],
                          days['2026-12-14']['unverified']), (0, 0, 1))
        self.assertEqual(days['2026-12-13']['unverified'], 1)
        close = self.read('day/2026-12-14.json')['events'][0]
        self.assertIsNone(close['pnl'])
        self.assertFalse(close['verified'])

    def test_fetch_failure_keeps_archive_and_reports_note(self):
        self.build()
        before = json.loads((self.archive / 'signals.json').read_text())
        with patch.object(lighter_daily, 'fetch_candles', side_effect=RuntimeError('offline')):
            lighter_daily.build(STATUS, dict(history=HISTORY), self.archive, self.out, now=NOW)
        self.assertEqual(json.loads((self.archive / 'signals.json').read_text()), before)
        self.assertIn('offline', self.read('summary.json')['note'])
        self.assertEqual(self.read('summary.json')['notes'], [dict(code='signals', detail='offline')])

    def test_weeks_sum_pnl_with_zero_fees(self):
        self.build()
        weeks = {w['start']: w for w in self.read('summary.json')['weeks']}
        self.assertEqual(set(weeks), {'2026-12-07', '2026-12-14'})  # Mondays
        week = weeks['2026-12-14']
        self.assertEqual(week['days'], 1)
        self.assertEqual(week['pnl'], -3.89)
        self.assertEqual(week['fees'], 0.0)
        self.assertEqual(week['after_fees'], week['pnl'])
        self.assertEqual((week['opens'], week['closes']), (1, 1))
        self.assertEqual(weeks['2026-12-07']['pnl'], 1.25)

    def test_bot_signal_is_the_bots_rule(self):
        from lighter_signals import Signal
        window = candles(500)
        last = Signal(window[-1].time, 0, 0, 0, 0, -1, -1, '')
        with patch.object(lighter_daily, 'defer_conflicting_entries', return_value=iter([last])) as defer, \
             patch.object(lighter_daily, 'ema_scalping', return_value=['p']) as ema:
            point = lighter_daily.bot_signal(window, ut_side=-1)
        self.assertEqual((point.side, point.ut_side), (-1, -1))
        ema.assert_called_once_with(window, confirmation_bars=2, trend_confirm_short_exit=True)
        defer.assert_called_once_with(window, ['p'])

    def test_text_report_renders_status_and_missing_status(self):
        root = Path(__file__).resolve().parents[1]
        status = Path(self.temp.name) / 'lighter-status.json'
        out = Path(self.temp.name) / 'report.txt'
        status.write_text(json.dumps(dict(STATUS, paused=True)), encoding='utf-8')
        subprocess.run([sys.executable, str(root / 'lighter_report.py'), str(status), str(out)],
                       check=True)
        text = out.read_text(encoding='utf-8')
        self.assertIn('perpbtclighter | Lighter BTC/USDC perpetual', text)
        self.assertIn('Paused:', text)
        self.assertIn('stop (not necessarily active): 42488.68', text)  # fixture status is stale by run time
        self.assertIn('phase: initial', text)
        self.assertIn('Realized P&L: -3.89000000 USDC', text)
        subprocess.run([sys.executable, str(root / 'lighter_report.py'),
                        str(Path(self.temp.name) / 'missing.json'), str(out)], check=True)
        self.assertIn('waiting for first bot update', out.read_text(encoding='utf-8'))


if __name__ == '__main__':
    unittest.main()
