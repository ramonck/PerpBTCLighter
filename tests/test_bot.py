import argparse
import contextlib
import io
from decimal import Decimal as D
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest import mock

import lighter_bot
from lighter_bot import Bot
from lighter_client import LighterError
from lighter_signals import STEP, Signal, desired_side, ut_bot_series, Candle

CUTOFF = int(time.time() * 1000) // STEP * STEP
PRICE = 42000.0


def point(side, ut_side=None, allow_open=True, when=CUTOFF):
    return Signal(when, PRICE + 100, PRICE - 100, 1.0, 1.0, side, side, '',
                  False, allow_open, None, side if ut_side is None else ut_side)


class FakeClient:
    """In-memory Lighter: market orders fill instantly at the mark."""

    def __init__(self, free=100.0, price=PRICE):
        self.free = free
        self.price = price
        self.pos = None
        self.orders = []
        self.next_index = 1000
        self.calls = []
        self.fail_stop = False
        self.fail_modify = False

    def market(self):
        return dict(symbol='BTC', market_index=1, size_decimals=5, price_decimals=1,
                    min_base_amount=0.00007, min_quote_amount=10.0,
                    mark_price=self.price, index_price=self.price, status='active')

    def mark_price(self):
        return self.price

    def account(self):
        self.calls.append(('account',))
        return dict(free_usdc=self.free, collateral=self.free)

    def account_and_position(self):
        self.calls.append(('account_and_position',))
        return dict(free_usdc=self.free, collateral=self.free,
                    position=dict(self.pos) if self.pos else None)

    def position(self):
        return dict(self.pos) if self.pos else None

    def open_orders(self):
        return [dict(o) for o in self.orders]

    def set_leverage(self, leverage, isolated=True):
        self.calls.append(('set_leverage', leverage, isolated))

    def market_order(self, is_buy, size, worst_price, reduce_only=False, client_order_index=None):
        self.calls.append(('market', is_buy, size, worst_price, reduce_only))
        if reduce_only:
            assert self.pos and self.pos['long'] != is_buy
            self.pos = None
        else:
            assert not self.pos
            self.pos = dict(long=is_buy, size=size, entry_price=self.price,
                            margin=None, unrealized_pnl=0.0, margin_mode=1,
                            initial_margin_fraction=1000)
        return dict(client_order_index=client_order_index or 1, tx_hash='0xmarket')

    def place_stop(self, position_long, size, trigger_price, client_order_index=None):
        self.calls.append(('stop', position_long, size, trigger_price))
        if self.fail_stop:
            raise LighterError('stop rejected')
        self.next_index += 1
        self.orders.append(dict(order_index=self.next_index,
                                client_order_index=client_order_index or self.next_index,
                                type='STOP_LOSS', is_ask=position_long, reduce_only=True,
                                trigger_price=trigger_price, price=trigger_price,
                                remaining_base_amount=size, status='open'))
        return dict(client_order_index=client_order_index or self.next_index, tx_hash='0xstop')

    def modify_stop(self, order_index, size, trigger_price, position_long):
        self.calls.append(('modify', order_index, size, trigger_price))
        if self.fail_modify:
            raise LighterError('modify rejected')
        for order in self.orders:
            if order['order_index'] == order_index:
                order['trigger_price'] = trigger_price
        return dict(tx_hash='0xmodify')

    def cancel_order(self, order_index):
        self.calls.append(('cancel', order_index))
        self.orders = [o for o in self.orders if o['order_index'] != order_index]
        return dict(tx_hash='0xcancel')


def args(state_dir, manual=None, **overrides):
    values = dict(margin_usdt=D('50'), margin_pct=D('60'), leverage=D('10'), stop_bps=100,
                  breakeven_bps=100, trail_bps=50, no_ut_timing=False,
                  manual_command_file=str(manual) if manual else None,
                  state_dir=str(state_dir), credentials_dir=None, account_index=None,
                  api_key_index=None, base_url='https://example.invalid', check=False)
    values.update(overrides)
    return argparse.Namespace(**values)


class BotHarness(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.manual = self.dir / 'control.json'
        self.client = FakeClient()
        self.bot = Bot(args(self.dir, self.manual), client=self.client)
        self.signal_patch = mock.patch.object(lighter_bot, 'signal')
        self.signal = self.signal_patch.start()
        self.signal.return_value = point(-1)

    def tearDown(self):
        self.signal_patch.stop()
        self.tmp.cleanup()

    def cycle(self, sig=None):
        if sig is not None:
            self.signal.return_value = sig
            self.bot.point = None
        self.bot.run_once()

    def command(self, action, cid='c1', age=0):
        self.manual.write_text(json.dumps(
            dict(id=cid, action=action, time=time.time() - age)))

    def status(self):
        return json.loads((self.dir / 'lighter-status.json').read_text())


class EntryTests(BotHarness):
    def test_short_entry_sizes_sixty_percent_and_places_stop(self):
        self.cycle(point(-1))
        self.assertIsNotNone(self.client.pos)
        self.assertFalse(self.client.pos['long'])
        # 60% of 100 USDC = 60 margin, 10x, at 42000 -> 0.01428 BTC floored to 5dp
        self.assertEqual(self.client.pos['size'], 0.01428)
        self.assertIn(('set_leverage', 10, True), self.client.calls)
        stop = self.bot.state['stop']
        self.assertEqual(stop['phase'], 'initial')
        self.assertAlmostEqual(stop['trigger_price'], PRICE * 1.01)
        self.assertEqual(self.status()['desired'], -1)

    def test_minimum_margin_fifty_when_sixty_percent_is_less(self):
        self.client.free = 60.0
        self.cycle(point(1))
        self.assertEqual(self.bot.state['last_open']['margin'], 50.0)

    def test_margin_rule_examples(self):
        for free, expected in ((50.0, 50.0), (83.33, 50.0), (100.0, 60.0), (200.0, 120.0)):
            self.bot.balance = free
            self.assertEqual(self.bot.entry_margin(), expected, free)

    def test_no_entry_when_free_below_fifty_floor(self):
        self.client.free = 49.0
        self.cycle(point(-1))
        self.assertIsNone(self.client.pos)

    def test_no_entry_when_ut_disagrees(self):
        self.cycle(point(-1, ut_side=1))
        self.assertIsNone(self.client.pos)
        self.assertIn('waiting for fresh trend', self.status()['phase'])

    def test_no_entry_when_insufficient_usdc(self):
        self.client.free = 20.0
        self.cycle(point(-1))
        self.assertIsNone(self.client.pos)

    def test_stop_failure_closes_position_and_blocks_side(self):
        self.client.fail_stop = True
        self.cycle(point(-1))
        self.assertIsNone(self.client.pos)
        self.assertEqual(self.bot.state['entry_block']['side'], -1)
        self.assertEqual(self.bot.state['last_close']['reason'], 'Stop placement failed')


class ExitAndBlockTests(BotHarness):
    def open_short(self):
        self.cycle(point(-1))
        assert self.client.pos

    def test_bounce_exit_then_reentry_when_ut_realigns(self):
        self.open_short()
        self.cycle(point(-1, ut_side=1))          # bounce: flat, no block
        self.assertIsNone(self.client.pos)
        self.assertNotIn('entry_block', self.bot.state)
        self.bot.state.pop('entry_signal', None)  # next candle in real life
        self.cycle(point(-1, ut_side=-1))         # realign: re-enter
        self.assertIsNotNone(self.client.pos)

    def test_stop_execution_blocks_until_desired_flat(self):
        self.open_short()
        self.client.pos = None                    # stop executed on exchange
        self.client.orders = []
        self.cycle(point(-1))
        self.assertEqual(self.bot.state['last_close']['reason'], 'Stop loss')
        self.assertEqual(self.bot.state['entry_block']['reason'], 'stop')
        self.bot.state.pop('entry_signal', None)
        self.cycle(point(-1))                     # still blocked
        self.assertIsNone(self.client.pos)
        self.cycle(point(-1, ut_side=1))          # desired flat: block clears
        self.assertNotIn('entry_block', self.bot.state)
        self.bot.state.pop('entry_signal', None)
        self.cycle(point(-1))
        self.assertIsNotNone(self.client.pos)

    def test_ema_flip_reverses_after_close(self):
        self.open_short()
        self.cycle(point(1))                      # flip: close, reversal armed
        self.assertIsNone(self.client.pos)
        self.assertIn('reversal', self.bot.state)
        self.cycle(point(1))                      # UT aligned: open long
        self.assertTrue(self.client.pos['long'])
        self.assertNotIn('reversal', self.bot.state)

    def test_reversal_waits_for_ut_alignment(self):
        self.open_short()
        self.cycle(point(1, ut_side=-1))
        self.assertIsNone(self.client.pos)
        self.cycle(point(1, ut_side=-1))
        self.assertIsNone(self.client.pos)
        self.assertIn('waiting for UT Bot alignment', self.status()['phase'])
        self.cycle(point(1, ut_side=1))
        self.assertTrue(self.client.pos['long'])


class TrailingStopTests(BotHarness):
    def open_long(self):
        self.cycle(point(1))
        assert self.client.pos

    def test_breakeven_then_trailing_ratchet(self):
        self.open_long()
        self.assertAlmostEqual(self.bot.state['stop']['trigger_price'], PRICE * 0.99)
        self.client.price = PRICE * 1.01          # +1%: breakeven + trail 0.5%
        self.cycle(point(1))
        stop = self.bot.state['stop']
        self.assertEqual(stop['phase'], 'trailing')
        self.assertAlmostEqual(stop['trigger_price'], PRICE * 1.01 * 0.995)
        self.client.price = PRICE * 1.005         # pullback: never loosens
        self.cycle(point(1))
        self.assertAlmostEqual(self.bot.state['stop']['trigger_price'], PRICE * 1.01 * 0.995)
        self.client.price = PRICE * 1.02          # new best: ratchets up
        self.cycle(point(1))
        self.assertAlmostEqual(self.bot.state['stop']['trigger_price'], PRICE * 1.02 * 0.995)

    def test_no_move_before_breakeven(self):
        self.open_long()
        self.client.price = PRICE * 1.005
        self.cycle(point(1))
        self.assertEqual(self.bot.state['stop']['phase'], 'initial')
        self.assertFalse([c for c in self.client.calls if c[0] == 'modify'])

    def test_breakeven_only_when_trail_disabled(self):
        self.bot = Bot(args(self.dir, self.manual, trail_bps=0), client=self.client)
        self.open_long()
        self.client.price = PRICE * 1.015
        self.cycle(point(1))
        stop = self.bot.state['stop']
        self.assertEqual(stop['phase'], 'breakeven')
        self.assertAlmostEqual(stop['trigger_price'], PRICE)

    def test_modify_failure_keeps_old_stop_and_position(self):
        self.open_long()
        self.client.fail_modify = True
        self.client.price = PRICE * 1.02
        self.cycle(point(1))
        self.assertIsNotNone(self.client.pos)
        self.assertAlmostEqual(self.bot.state['stop']['trigger_price'], PRICE * 0.99)

    def test_missing_stop_is_replaced_or_position_closed(self):
        self.open_long()
        self.client.orders = []                   # stop vanished
        self.bot._stop_checked_at = 0             # liveness window elapsed
        self.cycle(point(1))
        self.assertIsNotNone(self.client.pos)
        self.assertEqual(len(self.client.orders), 1)   # re-placed
        self.client.orders = []
        self.client.fail_stop = True
        self.bot._stop_checked_at = 0
        self.cycle(point(1))
        self.assertIsNone(self.client.pos)        # fail-closed


class ManualAndPauseTests(BotHarness):
    def test_manual_open_holds_through_bounce(self):
        self.signal.return_value = point(-1, ut_side=1)
        self.command('open')
        self.cycle()
        self.assertIsNotNone(self.client.pos)
        self.cycle(point(-1, ut_side=1))          # bounce: manual holds
        self.assertIsNotNone(self.client.pos)

    def test_manual_close_blocks_until_ema_changes(self):
        self.cycle(point(-1))
        self.command('close')
        self.cycle(point(-1))
        self.assertIsNone(self.client.pos)
        self.assertEqual(self.bot.state['entry_block']['reason'], 'manual')
        self.bot.state.pop('entry_signal', None)
        self.cycle(point(-1))
        self.assertIsNone(self.client.pos)

    def test_pause_blocks_entries_but_not_stop_management(self):
        self.command('pause')
        self.cycle(point(-1))
        self.assertTrue(self.bot.state['paused'])
        self.cycle(point(-1))
        self.assertIsNone(self.client.pos)
        self.command('resume', cid='c2')
        self.cycle(point(-1))
        self.assertFalse(self.bot.state['paused'])
        self.bot.state.pop('entry_signal', None)
        self.cycle(point(-1))
        self.assertIsNotNone(self.client.pos)

    def test_stop_closes_position_and_pauses_until_resume(self):
        self.cycle(point(-1))
        self.assertIsNotNone(self.client.pos)
        self.command('stop')
        self.cycle(point(-1))
        self.assertIsNone(self.client.pos)
        self.assertTrue(self.bot.state['paused'])
        self.assertEqual(self.bot.state['last_close']['reason'], 'Manual stop')
        self.assertEqual(self.status()['last_manual']['action'], 'stop')
        self.bot.state.pop('entry_signal', None)
        self.cycle(point(-1))                     # stopped: no re-entry
        self.assertIsNone(self.client.pos)
        self.command('resume', cid='c2')
        self.cycle(point(-1))
        self.bot.state.pop('entry_signal', None)
        self.cycle(point(-1))
        self.assertIsNotNone(self.client.pos)

    def test_stop_when_flat_just_pauses(self):
        self.command('stop')
        self.cycle(point(-1))
        self.assertIsNone(self.client.pos)
        self.assertTrue(self.bot.state['paused'])

    def test_manual_open_overrides_stop(self):
        self.command('stop')
        self.cycle(point(-1, ut_side=1))
        self.command('open', cid='c2')
        self.cycle(point(-1, ut_side=1))
        self.assertIsNotNone(self.client.pos)

    def test_signal_not_refetched_before_next_candle_close(self):
        self.cycle(point(-1))
        calls = self.signal.call_count
        self.bot.run_once()                       # same candle: cached
        self.bot.run_once()
        self.assertEqual(self.signal.call_count, calls)

    def test_stop_liveness_throttled_between_checks(self):
        self.cycle(point(1))
        self.client.orders = []                   # vanished, but inside window
        self.cycle(point(1))
        self.assertIsNotNone(self.client.pos)     # not yet detected (<=30s)
        self.bot._stop_checked_at = 0             # window elapsed: detected
        self.cycle(point(1))
        self.assertEqual(len(self.client.orders), 1)   # re-placed

    def test_stale_and_replayed_commands_ignored(self):
        self.command('open', age=3600)
        self.cycle(point(-1, ut_side=1))
        self.assertIsNone(self.client.pos)


class CheckModeTests(BotHarness):
    def run_check(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.bot.run_once(check=True)
        return json.loads(out.getvalue().strip().splitlines()[-1])

    def test_check_reports_account_read_failure_with_credentials(self):
        self.client._has_credentials = lambda: True
        self.client.account_and_position = mock.Mock(side_effect=LighterError('account lookup failed: boom'))
        report = self.run_check()
        self.assertEqual(report['account'], 'error')
        self.assertIn('boom', report['account_error'])
        self.assertIsNone(report['usdc'])

    def test_check_without_credentials_is_public_only(self):
        self.client._has_credentials = lambda: False
        self.client.account_and_position = mock.Mock(side_effect=LighterError('no credentials'))
        report = self.run_check()
        self.assertEqual(report['account'], 'no credentials')
        self.assertNotIn('account_error', report)

    def test_check_with_account_reports_balance(self):
        report = self.run_check()
        self.assertEqual(report['account'], 'ok')
        self.assertEqual(report['usdc'], 100.0)
        self.assertEqual(report['next_margin'], 60.0)


class StopLookupTests(BotHarness):
    def test_stop_index_lookup_retries_until_the_order_appears(self):
        appear = [[], [], [dict(order_index=7, client_order_index=55, type='stop-loss',
                                reduce_only=True)]]
        self.client.open_orders = lambda: appear.pop(0) if appear else []
        with mock.patch.object(lighter_bot.time, 'sleep') as sleep:
            self.assertEqual(self.bot.find_stop_order(55), 7)
        self.assertEqual(sleep.call_count, 2)

    def test_stop_index_lookup_gives_up_quickly(self):
        self.client.open_orders = lambda: []
        with mock.patch.object(lighter_bot.time, 'sleep'):
            self.assertIsNone(self.bot.find_stop_order(55))


class SignalTests(unittest.TestCase):
    def test_desired_side_needs_ut_agreement(self):
        self.assertEqual(desired_side(point(1, ut_side=1)), 1)
        self.assertEqual(desired_side(point(1, ut_side=-1)), 0)
        self.assertEqual(desired_side(point(0, ut_side=1)), 0)

    def test_ut_bot_warmup_and_state(self):
        candles = []
        price = 100.0
        for i in range(700):
            price *= 1.001
            candles.append(Candle((i + 1) * STEP, price, price * 1.001,
                                  price * 0.999, price, 1.0))
        series = ut_bot_series(candles)
        self.assertEqual(series[candles[100].time], 0)
        self.assertEqual(series[candles[-1].time], 1)


if __name__ == '__main__':
    unittest.main()
