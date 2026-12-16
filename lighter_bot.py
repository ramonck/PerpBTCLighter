"""BTC perpetual bot for Lighter.

Strategy state machine: EMA confirm-2 + UT Bot 30m timing,
bounce exits, entry blocks, manual commands), adapted to Lighter execution:
market IOC entries with a worst-price bound, a native reduce-only stop-loss
placed immediately after entry, and — because Lighter has no gas fees — the
stop is moved to breakeven at +1% and then trailed 0.5% behind the best price
via modify_order, ratcheting only.
"""
import argparse
from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal as D
from pathlib import Path
from urllib.request import HTTPSHandler, Request, build_opener
import json
import os
import random
import time

from lighter_client import LighterClient, LighterError
from lighter_signals import Candle, STEP, ema_scalping, defer_conflicting_entries, desired_side, ut_bot_state

MANUAL_MAX_AGE = 120     # seconds a manual command from the report page / MCP stays valid
SLIPPAGE_BPS = 50        # worst-price bound for market orders: 0.5% through the mark
FILL_TIMEOUT = 15        # seconds to wait for a market order to show in the position
TRAIL_MIN_STEP_BPS = 5   # only modify the stop when it improves by >= 0.05% of price
LOOP_SECONDS = 5
SIGNAL_BUFFER_SECONDS = 2   # wait this long past a 15m boundary before fetching candles
SIGNAL_RETRY_SECONDS = 10   # backoff when the fresh candle is not published yet
STOP_CHECK_SECONDS = 30     # native-stop liveness re-check cadence (trailing is every loop)


def now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def save(path, record):
    temp = path.with_suffix('.tmp')
    with temp.open('w') as stream:
        json.dump(record, stream)
        stream.flush()
        os.fsync(stream.fileno())
    temp.replace(path)


# One keep-alive opener for Aster candle fetches (one fetch per closed 15m
# candle; reusing the TLS connection avoids a handshake on the entry path).
_ASTER = build_opener(HTTPSHandler())
_ASTER.addheaders = [('Connection', 'keep-alive')]


def signal():
    # 1500 candles: the EMA uses the last 500, the UT Bot 30m timing needs the
    # longer history for its ATR-300 warmup (600 closed 15m candles minimum).
    url = 'https://fapi.asterdex.com/fapi/v3/klines?symbol=BTCUSDT&interval=15m&limit=1500'
    with _ASTER.open(Request(url), timeout=7) as response:
        rows = json.load(response)
    cutoff = int(time.time() * 1000) // STEP * STEP
    candles = [Candle(row[6] + 1, *map(float, row[1:6])) for row in rows if row[6] + 1 <= cutoff]
    if (len(candles) < 1300 or candles[-1].time != cutoff
            or any(b.time - a.time != STEP for a, b in zip(candles, candles[1:]))):
        raise RuntimeError('15-minute candle history is incomplete')
    window = candles[-500:]
    point = list(defer_conflicting_entries(window, ema_scalping(
        window, confirmation_bars=2, trend_confirm_short_exit=True)))[-1]
    ut = ut_bot_state(candles)
    if not ut:
        raise RuntimeError('UT Bot 30m history is incomplete')
    return replace(point, ut_side=ut)


def ema_flip(pos, point, cutoff):
    if not pos or point is None or point.time != cutoff:
        return False
    return point.side == (-1 if pos['long'] else 1)


def reversal_due(pos, point, cutoff):
    """An open position meets an opposite EMA side on the latest closed 15m candle."""
    return ema_flip(pos, point, cutoff)


def load_credentials(args):
    """Account index / API key index / API private key from credential files.

    Systemd LoadCredential directory ($CREDENTIALS_DIRECTORY)
    or --credentials-dir, containing files account-index, api-key-index and
    api-private-key (mode 600). CLI flags override the index files. Returns
    (account_index, api_key_index, api_private_key) with Nones when absent
    (read-only --check without credentials).
    """
    directory = getattr(args, 'credentials_dir', None) or os.environ.get('CREDENTIALS_DIRECTORY')
    values = {}
    if directory:
        for name in ('account-index', 'api-key-index', 'api-private-key'):
            path = Path(directory) / name
            if path.exists():
                values[name] = path.read_text().strip()
    account_index = getattr(args, 'account_index', None)
    if account_index is None and values.get('account-index'):
        account_index = int(values['account-index'])
    api_key_index = getattr(args, 'api_key_index', None)
    if api_key_index is None and values.get('api-key-index'):
        api_key_index = int(values['api-key-index'])
    return account_index, api_key_index, values.get('api-private-key') or None


class Bot:
    def __init__(self, args, client=None):
        self.margin = float(args.margin_usdt)
        # Dynamic sizing: each new entry uses this share of the free USDC,
        # never less than --margin-usdt (the sizing rule: 50 USDC floor / 60%).
        self.margin_pct = float(args.margin_pct)
        if not 0 <= self.margin_pct <= 90:
            raise RuntimeError('Invalid --margin-pct: use 0 (off) to 90')
        self.leverage = int(args.leverage)
        if not 1 <= self.leverage <= 50:
            raise RuntimeError('Invalid --leverage: BTC on Lighter allows 1 to 50')
        self.stop_bps = args.stop_bps
        if not 0 < self.stop_bps < 10000:
            raise RuntimeError('Invalid --stop-bps: use 1 to 9999')
        # Move the stop to entry after this many bps in profit (0 disables),
        # then trail it --trail-bps behind the best price (0 disables trailing).
        self.breakeven_bps = getattr(args, 'breakeven_bps', 100)
        self.trail_bps = getattr(args, 'trail_bps', 50)
        if not 0 <= self.breakeven_bps < 10000 or not 0 <= self.trail_bps < 10000:
            raise RuntimeError('Invalid --breakeven-bps/--trail-bps: use 0 (off) to 9999')
        self.ut_timing = not getattr(args, 'no_ut_timing', False)
        self.manual_file = Path(args.manual_command_file) if getattr(args, 'manual_command_file', None) else None
        base = getattr(args, 'state_dir', None) or os.environ.get('STATE_DIRECTORY') or '.'
        self.base = Path(base)
        self.base.mkdir(parents=True, exist_ok=True)
        self.path = self.base / 'lighter-state.json'
        self.status_path = self.base / 'lighter-status.json'
        self.state = json.loads(self.path.read_text()) if self.path.exists() else {}
        self.point = None
        self.price = None
        self.pos = None
        self.position_observed = False
        self.balance = None
        self.market = None
        self._balance_at = 0.0
        self._signal_retry_at = 0.0
        self._stop_checked_at = 0.0
        self._leverage_set = False
        if client is not None:
            self.client = client
        else:
            account_index, api_key_index, api_private_key = load_credentials(args)
            if not args.check and (account_index is None or api_key_index is None or not api_private_key):
                raise RuntimeError('Missing Lighter credentials: need account-index, '
                                   'api-key-index and api-private-key credential files')
            self.client = LighterClient(account_index=account_index, api_key_index=api_key_index,
                                        api_private_key=api_private_key,
                                        base_url=getattr(args, 'base_url', 'https://mainnet.zklighter.elliot.ai'))

    # -- strategy helpers ---------------------------------------------------

    def desired(self, point=None):
        """Side the strategy wants held now: EMA trend while UT agrees, else flat."""
        point = point or self.point
        if point is None:
            return 0
        return desired_side(point) if getattr(self, 'ut_timing', True) else point.side

    def set_entry_block(self, side, reason):
        if side:
            self.state['entry_block'] = dict(side=side, reason=reason, time=now())

    def refresh_entry_block(self):
        """Clear an entry block whose wait is over.

        A stop block clears once the desired state passes through flat or
        flips; a manual-close block clears once the EMA side changes.
        """
        block = self.state.get('entry_block')
        if not block or self.point is None:
            return
        if block.get('reason') == 'manual':
            clear = bool(self.point.side) and self.point.side != block['side']
        else:
            clear = self.desired() != block['side']
        if clear:
            del self.state['entry_block']
            self.persist()

    def entry_margin(self):
        """Margin for the next entry: the configured minimum, or the dynamic share when larger."""
        if not self.margin_pct or self.balance is None:
            return self.margin
        share = int(self.balance * self.margin_pct) / 100  # floor to cents
        return max(self.margin, share)

    def manual_command(self):
        """A fresh, unseen manual command from the report page / MCP, or None."""
        if not self.manual_file:
            return None
        try:
            cmd = json.loads(self.manual_file.read_text())
        except (OSError, ValueError):
            return None
        if (not isinstance(cmd, dict) or cmd.get('action') not in ('open', 'close', 'pause', 'resume', 'stop')
                or not isinstance(cmd.get('id'), str) or cmd['id'] == self.state.get('manual_seen')):
            return None
        self.state['manual_seen'] = cmd['id']
        self.persist()
        if not isinstance(cmd.get('time'), (int, float)) or abs(time.time() - cmd['time']) > MANUAL_MAX_AGE:
            print(f'{now()} Manual {cmd["action"]} ignored: stale command', flush=True)
            return None
        self.state['last_manual'] = dict(action=cmd['action'], time=now())
        self.persist()
        print(f'{now()} Manual {cmd["action"]} command received', flush=True)
        return cmd

    def persist(self):
        save(self.path, self.state)

    def log_history(self, kind, entry):
        history = self.state.setdefault('history', [])
        history.append(dict(entry, kind=kind))
        self.state['history'] = history[-500:]

    def status(self, phase, error=None):
        save(self.status_path, dict(
            updated=now(), phase=phase, error=error, bot='perpbtclighter',
            margin=self.margin, margin_pct=self.margin_pct or None,
            next_margin=self.entry_margin() if not self.pos else None,
            leverage=self.leverage, price=self.price,
            stop_bps=self.stop_bps, breakeven_bps=self.breakeven_bps, trail_bps=self.trail_bps,
            position=self.pos, usdc=self.balance,
            trend=None if self.point is None else self.point.side,
            ut_side=None if self.point is None else self.point.ut_side,
            desired=None if self.point is None else self.desired(),
            entry_block=self.state.get('entry_block'), stop=self.state.get('stop'),
            paused=bool(self.state.get('paused')), last_manual=self.state.get('last_manual'),
            manual_position=bool(self.state.get('manual_position')),
            ema_flip=ema_flip(self.pos, self.point, int(time.time() * 1000) // STEP * STEP),
            position_observed=self.position_observed,
            history=self.state.get('history', [])[-10:],
            reversal=self.state.get('reversal'),
            last_open=self.state.get('last_open'), last_close=self.state.get('last_close')))

    # -- execution ------------------------------------------------------------

    def worst_price(self, is_buy):
        factor = 1 + SLIPPAGE_BPS / 10000 if is_buy else 1 - SLIPPAGE_BPS / 10000
        return self.price * factor

    def wait_position(self, want_open, timeout=FILL_TIMEOUT):
        """Poll until the position matches want_open; return the position or None."""
        deadline = time.time() + timeout
        delay = 0.15
        while True:
            pos = self.client.position()
            if bool(pos) == want_open:
                return pos
            if time.time() >= deadline:
                return pos
            time.sleep(delay)
            delay = min(delay * 2, 1.0)

    def record_close(self, reason, exit_price=None):
        opened = self.state.get('last_open') or {}
        entry_price = opened.get('price')
        size = opened.get('size')
        pnl = None
        if entry_price and size and exit_price:
            sign = 1 if opened.get('long') else -1
            pnl = round(sign * (exit_price - entry_price) * size, 6)
        close = dict(time=now(), long=opened.get('long'), price=exit_price, size=size,
                     margin=opened.get('margin'), reason=reason, pnl_usdc=pnl,
                     # The close itself is confirmed (position observed flat);
                     # PnL is estimated from the mark/trigger at detection,
                     # since Lighter fill prices are not read back.
                     verified=True, open_time=opened.get('time'))
        self.state['last_close'] = close
        self.log_history('close', close)
        self.state.pop('stop', None)
        self.state.pop('manual_position', None)
        self.state.pop('entered', None)
        if reason in ('Stop loss', 'Breakeven stop', 'Trailing stop'):
            self.set_entry_block(1 if opened.get('long') else -1, 'stop')
        elif reason == 'Manual close':  # 'Manual stop' needs no block: paused until resume
            self.set_entry_block(1 if opened.get('long') else -1, 'manual')
        self.persist()
        print(f'{now()} Closed ({reason}) pnl~{pnl} USDC', flush=True)
        return close

    def close_position(self, reason):
        """Market-close the open position (reduce-only); True when confirmed flat."""
        pos = self.pos
        if not pos:
            return True
        # Cancel the native stop first so it cannot fire into a flat account;
        # if cancelling fails the reduce-only close still proceeds and the
        # leftover stop is cleaned up while flat.
        stop = self.state.get('stop') or {}
        if stop.get('order_index') is not None:
            try:
                self.client.cancel_order(stop['order_index'])
            except LighterError as error:
                print(f'{now()} Stop cancel before close failed: {error}', flush=True)
        self.client.market_order(is_buy=not pos['long'], size=pos['size'],
                                 worst_price=self.worst_price(not pos['long']),
                                 reduce_only=True)
        remaining = self.wait_position(want_open=False)
        if remaining:
            raise RuntimeError(f'Close ({reason}) not confirmed flat; position still open')
        self.pos = None
        self.record_close(reason, exit_price=self.price)
        return True

    def place_stop(self, pos):
        """Place the initial native stop for a fresh position; fail-closed."""
        sign = 1 if pos['long'] else -1
        trigger = pos['entry_price'] * (1 - sign * self.stop_bps / 10000)
        placed = self.client.place_stop(position_long=pos['long'], size=pos['size'],
                                        trigger_price=trigger)
        order_index = self.find_stop_order(placed.get('client_order_index'))
        self.state['stop'] = dict(order_index=order_index,
                                  client_order_index=placed.get('client_order_index'),
                                  trigger_price=trigger, phase='initial',
                                  best_price=pos['entry_price'], entry_price=pos['entry_price'],
                                  long=pos['long'], size=pos['size'])
        self.persist()
        self._stop_checked_at = time.time()
        print(f'{now()} Native stop placed at {trigger:.1f} (order {order_index})', flush=True)

    def find_stop_order(self, client_order_index, attempts=4, delay=0.75):
        """Resolve the exchange order_index of our stop from open orders.

        A just-sent stop can take a moment to appear in the active orders, so
        the lookup retries briefly; an unresolved index is resolved later by
        the liveness check (matching client_order_index).
        """
        for attempt in range(attempts):
            for order in self.client.open_orders():
                if client_order_index is not None and order.get('client_order_index') == client_order_index:
                    return order.get('order_index')
                if order.get('reduce_only') and 'STOP' in str(order.get('type', '')).upper():
                    return order.get('order_index')
            if attempt + 1 < attempts:
                time.sleep(delay)
        return None

    def stop_live(self, force=False):
        # Liveness is re-checked at most every STOP_CHECK_SECONDS; between
        # checks the stop is assumed live (it is a native reduce-only order).
        # Trailing/breakeven modifies still run every loop. A vanished stop
        # is therefore detected within ~30s and then re-placed or the
        # position is closed (fail-closed, just not instantaneous).
        if not force and time.time() - self._stop_checked_at < STOP_CHECK_SECONDS:
            return True
        self._stop_checked_at = time.time()
        return self._stop_live_now()

    def _stop_live_now(self):
        stop = self.state.get('stop') or {}
        if stop.get('order_index') is None and stop.get('client_order_index') is None:
            return False
        for order in self.client.open_orders():
            if stop.get('order_index') is not None and order.get('order_index') == stop['order_index']:
                return True
            if (stop.get('client_order_index') is not None
                    and order.get('client_order_index') == stop['client_order_index']):
                if stop.get('order_index') is None:
                    stop['order_index'] = order.get('order_index')
                    self.persist()
                return True
        return False

    def maybe_trail_stop(self):
        """Breakeven at +breakeven_bps, then trail --trail_bps behind best price.

        Lighter charges no gas, so the stop is modified in place whenever the
        ratchet improves it by at least TRAIL_MIN_STEP_BPS. It never loosens.
        A failed modify keeps the previous stop live and retries next loop.
        Returns a phase string when a modify was sent, else None.
        """
        stop = self.state.get('stop')
        if not stop or not self.pos or not self.breakeven_bps:
            return None
        sign = 1 if self.pos['long'] else -1
        entry = stop.get('entry_price') or self.pos['entry_price']
        best = stop.get('best_price') or entry
        best = max(best, self.price) if sign > 0 else min(best, self.price)
        if best != stop.get('best_price'):
            stop['best_price'] = best
            self.persist()
        if sign * (best - entry) * 10000 < entry * self.breakeven_bps:
            return None
        candidate = entry
        phase = 'breakeven'
        if self.trail_bps:
            trailed = best * (1 - sign * self.trail_bps / 10000)
            if sign * (trailed - entry) > 0:
                candidate, phase = trailed, 'trailing'
        current = stop['trigger_price']
        improvement = sign * (candidate - current)
        if improvement < self.price * TRAIL_MIN_STEP_BPS / 10000:
            return None
        if stop.get('order_index') is None:
            stop['order_index'] = self.find_stop_order(stop.get('client_order_index'))
            if stop['order_index'] is None:
                raise RuntimeError('Native stop order not found for breakeven/trailing modify')
        try:
            self.client.modify_stop(order_index=stop['order_index'], size=self.pos['size'],
                                    trigger_price=candidate, position_long=self.pos['long'])
        except LighterError as error:
            print(f'{now()} Stop modify to {candidate:.1f} failed, keeping {current:.1f}: {error}',
                  flush=True)
            return None
        stop.update(trigger_price=candidate, phase=phase, size=self.pos['size'])
        self.persist()
        print(f'{now()} Stop moved to {candidate:.1f} ({phase})', flush=True)
        return f'Stop moved to {candidate:.1f} ({phase})'

    def open_position(self, side, reason):
        """Open a position on side (+1/-1) with dynamic margin; stop or fail closed."""
        # Sizing uses a fresh free balance, never the loop cache.
        self.balance = self.client.account()['free_usdc']
        self._balance_at = time.time()
        margin = self.entry_margin()
        if self.balance is None or self.balance < margin:
            self.status('Flat, insufficient USDC for configured margin')
            return False
        market = self.market or self.client.market()
        self.market = market
        notional = margin * self.leverage
        size = int(notional / self.price * 10 ** market['size_decimals']) / 10 ** market['size_decimals']
        if size < market['min_base_amount'] or size * self.price < market['min_quote_amount']:
            self.status('Flat, entry size below Lighter minimums')
            return False
        # Isolated leverage is set once (startup / first entry) and cached;
        # a failed set raises before any order is sent.
        if not self._leverage_set:
            self.client.set_leverage(self.leverage, isolated=True)
            self._leverage_set = True
        is_buy = side == 1
        self.state['entry_signal'] = self.point.time if self.point else None
        self.persist()
        self.client.market_order(is_buy=is_buy, size=size,
                                 worst_price=self.worst_price(is_buy), reduce_only=False)
        pos = self.wait_position(want_open=True)
        if not pos:
            print(f'{now()} Entry order did not fill (IOC); staying flat', flush=True)
            self.status('Entry order did not fill; flat')
            return False
        if pos['long'] != is_buy:
            raise RuntimeError('Position side after entry does not match the order')
        self.pos = pos
        opened = dict(time=now(), long=is_buy, price=pos['entry_price'], size=pos['size'],
                      margin=margin, reason=reason)
        self.state['last_open'] = opened
        self.state.update(entered=True, side=side)
        if reason == 'Manual open':
            self.state['manual_position'] = True
        self.log_history('open', opened)
        self.persist()
        print(f'{now()} Opened {"long" if is_buy else "short"} {pos["size"]} BTC '
              f'@ {pos["entry_price"]:.1f} margin {margin:.2f} USDC ({reason})', flush=True)
        try:
            self.place_stop(pos)
        except Exception as error:
            # Never hold an unprotected position: close immediately.
            print(f'{now()} Stop placement failed ({error}); closing position', flush=True)
            self.close_position('Stop placement failed')
            self.set_entry_block(side, 'stop')
            self.persist()
            self.status('Closed: native stop could not be placed')
            return False
        self.status('Position opened; native stop active')
        return True

    def cleanup_flat_orders(self):
        """Cancel leftover reduce-only stop orders while flat."""
        for order in self.client.open_orders():
            if order.get('reduce_only'):
                try:
                    self.client.cancel_order(order['order_index'])
                    print(f'{now()} Cancelled leftover stop order {order["order_index"]}', flush=True)
                except LighterError as error:
                    print(f'{now()} Leftover stop cancel failed: {error}', flush=True)
                    return True
        return False

    # -- main cycle -------------------------------------------------------------

    def run_once(self, check=False):
        self.position_observed = False
        self.market = self.client.market()
        self.price = self.client.mark_price()
        try:
            # One detailed-account call yields position + free balance.
            account = self.client.account_and_position()
            self.pos = account['position']
            self.balance = account['free_usdc']
            self._balance_at = time.time()
        except LighterError as error:
            if not check:
                raise
            # --check without credentials: public data only. With credentials,
            # a failed read is reported instead of silently looking "flat".
            self.pos, self.balance = None, None
            has_credentials = getattr(self.client, '_has_credentials', None)
            self.account_error = str(error) if has_credentials and has_credentials() else None
        self.position_observed = True
        cutoff = int(time.time() * 1000) // STEP * STEP
        if self.point is None or cutoff != self.point.time:
            # Fetch candles only once a new 15m candle has closed (plus a
            # small buffer for Aster to publish it); between closes the
            # cached signal is reused and only trailing runs. A failed
            # fetch backs off instead of hammering Aster every loop.
            if self.point is not None and time.time() < cutoff / 1000 + SIGNAL_BUFFER_SECONDS:
                pass  # boundary just crossed; keep last signal one more loop
            elif time.time() < self._signal_retry_at:
                pass
            else:
                try:
                    self.point = signal()
                except Exception:
                    self._signal_retry_at = time.time() + SIGNAL_RETRY_SECONDS
                    raise
        side, desired = self.point.side, self.desired()
        if check:
            report = dict(market=self.market, price=self.price, position=self.pos,
                          usdc=self.balance, next_margin=self.entry_margin(),
                                  leverage=self.leverage, signal=side,
                          ut_side=self.point.ut_side, desired=desired,
                          paused=bool(self.state.get('paused')),
                          account='ok' if self.position_observed and self.balance is not None
                          else ('error' if getattr(self, 'account_error', None) else 'no credentials'))
            if getattr(self, 'account_error', None):
                report['account_error'] = self.account_error
            print(json.dumps(report))
            self.status('Check only; no orders sent')
            return
        self.refresh_entry_block()
        manual = self.manual_command()
        if manual and manual['action'] == 'stop':
            # Stop = close any open position AND pause new entries until
            # resume (or an explicit manual open). Distinct from pause
            # (position kept and managed) and close (bot keeps trading).
            self.state['paused'] = True
            self.state.pop('reversal', None)
            self.state.pop('manual_open', None)
            self.persist()
            if self.pos:
                self.close_position('Manual stop')
                self.status('Stopped: position closed; entries paused until resume')
            else:
                self.status('Stopped: flat; entries paused until resume')
            return
        if manual and manual['action'] in ('pause', 'resume'):
            self.state['paused'] = manual['action'] == 'pause'
            self.persist()
            self.status('Paused: no new entries; position and stop management continue'
                        if self.state['paused'] else 'Resumed')
            return
        if manual and manual['action'] == 'close':
            if not self.pos:
                self.status('Manual close ignored: no open position')
                return
            # A manual close is final: no reversal follows, wait for a fresh trend.
            self.state.pop('reversal', None)
            self.state.pop('manual_open', None)
            self.persist()
            self.close_position('Manual close')
            self.status('Manual close done; flat')
            return
        if manual and manual['action'] == 'open':
            if self.pos:
                self.status('Manual open ignored: a position is already open')
                return
            if not side:
                self.status('Manual open ignored: EMA has no side')
                return
            self.state['manual_open'] = dict(side=side, requested=time.time())
            self.persist()
        if self.pos:
            sign = 1 if self.pos['long'] else -1
            if not self.state.get('entered'):
                self.state.update(entered=True, side=sign)
                self.persist()
            if reversal_due(self.pos, self.point, cutoff):
                # Persist the intent before closing, so a restart resumes the
                # same reversal instead of treating flat as a fresh entry.
                self.state['reversal'] = dict(signal_time=self.point.time, side=self.point.side,
                                              from_long=self.pos['long'], requested=now(),
                                              open_time=self.state.get('last_open', {}).get('time'))
                self.persist()
                self.close_position('EMA reversal')
                self.status('EMA reversal: closed, waiting to open opposite')
                return
            if (self.ut_timing and not self.state.get('manual_position')
                    and side == sign and desired == 0):
                # Countertrend bounce: EMA trend intact, UT wave against it.
                # Close and wait flat; re-entry allowed when UT realigns.
                self.close_position('UT bounce exit')
                self.status('UT bounce exit: flat until UT realigns with the EMA trend')
                return
            if not self.stop_live():
                # Protection vanished (or was never recorded): try to re-place
                # it once; if that fails, close rather than hold unprotected.
                try:
                    self.place_stop(self.pos)
                except Exception as error:
                    print(f'{now()} Native stop missing and re-place failed ({error}); closing',
                          flush=True)
                    self.close_position('Native protection missing')
                    self.status('Closed: native protection missing')
                    return
            phase = self.maybe_trail_stop()
            self.status(phase or 'Holding existing position; native stop remains active')
            return
        # Flat. A tracked open with no close means the stop executed (or the
        # position vanished): record it and block re-entry on that side.
        opened = self.state.get('last_open') or {}
        closed = self.state.get('last_close') or {}
        if opened.get('time', '') > closed.get('time', ''):
            stop = self.state.get('stop') or {}
            reason = {'breakeven': 'Breakeven stop', 'trailing': 'Trailing stop'}.get(
                stop.get('phase'), 'Stop loss')
            self.record_close(reason, exit_price=stop.get('trigger_price') or self.price)
            self.status(f'{reason} executed; flat')
            return
        if self.cleanup_flat_orders():
            self.status('Cancelling leftover native stop')
            return
        if self.state.get('reversal'):
            waiting = self.reversal_pending_reason()
            if waiting:
                self.status(f'EMA reversal: {waiting}')
                return
        wanted = self.state.get('manual_open')
        if wanted and (time.time() - wanted['requested'] > MANUAL_MAX_AGE * 3 or wanted['side'] != side):
            self.state.pop('manual_open')
            self.persist()
            wanted = None
            print(f'{now()} Manual open dropped: expired or EMA side changed', flush=True)
        if self.state.get('paused') and not wanted:
            self.status('Paused: no new entries')
            return
        # A manual open follows the EMA side alone (and overrides pause: it is
        # an explicit human action); other entries need EMA+UT agreement.
        entry_side = wanted['side'] if wanted else desired
        if not wanted:
            block = self.state.get('entry_block') or {}
            if not entry_side or block.get('side') == entry_side or not self.point.allow_open:
                self.status('Flat, waiting for fresh trend')
                return
            if (self.point.time == self.state.get('entry_signal')
                    and not self.state.get('reversal')):
                self.status('Flat, entry already used for this closed candle')
                return
        reason = 'Manual open' if wanted else 'EMA reversal' if self.state.get('reversal') else 'EMA trend'
        if self.open_position(entry_side, reason):
            if wanted:
                self.state.pop('manual_open', None)
            if self.state.get('reversal'):
                self.state.pop('reversal', None)
            self.persist()

    def reversal_pending_reason(self):
        """Return why an opposite entry must still wait, or None when it may open now."""
        reversal = self.state['reversal']
        closed = self.state.get('last_close') or {}
        if (not closed or closed.get('open_time') != reversal.get('open_time')
                or closed.get('time', '') < reversal['requested']):
            return 'waiting for verified close settlement'
        if self.pos:
            return 'waiting until flat'
        fresh = self.point
        if fresh is None or fresh.time != int(time.time() * 1000) // STEP * STEP:
            fresh = self.point = signal()
        if fresh.side != reversal['side'] or fresh.time < reversal['signal_time']:
            self.state.pop('reversal')
            # EMA flipped back to the side just closed: wait for a fresh
            # trend change instead of immediately re-entering it.
            self.set_entry_block(fresh.side, 'manual')
            self.persist()
            return 'cancelled, signal no longer valid after the close'
        if self.desired(fresh) != reversal['side']:
            return 'waiting for UT Bot alignment'
        if not fresh.allow_open:
            return 'waiting for deferred entry window'
        return None


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--margin-usdt', type=D, default=D('50'),
                        help='Minimum margin per entry in USDC (default 50)')
    parser.add_argument('--margin-pct', type=D, default=D('60'),
                        help='Size each new entry at this %% of free USDC (default 60, 0 = off); '
                             '--margin-usdt is the minimum')
    parser.add_argument('--leverage', type=D, default=D('10'))
    parser.add_argument('--stop-bps', type=int, default=100,
                        help='Initial native stop distance in bps (default 100 = 1%%)')
    parser.add_argument('--breakeven-bps', type=int, default=100,
                        help='Move the stop to the entry price after this many bps '
                             'in profit (default 100; 0 disables breakeven and trailing)')
    parser.add_argument('--trail-bps', type=int, default=50,
                        help='After breakeven, trail the stop this many bps behind the '
                             'best price (default 50 = 0.5%%; 0 disables trailing)')
    parser.add_argument('--no-ut-timing', action='store_true',
                        help='Enter/hold on the EMA trend alone, without UT Bot 30m timing')
    parser.add_argument('--manual-command-file',
                        help='Read open/close/pause/resume/stop commands from the report page / MCP here')
    parser.add_argument('--state-dir', help='State/status directory (default $STATE_DIRECTORY or .)')
    parser.add_argument('--credentials-dir',
                        help='Directory with account-index/api-key-index/api-private-key '
                             '(default $CREDENTIALS_DIRECTORY)')
    parser.add_argument('--account-index', type=int, help='Override account-index credential file')
    parser.add_argument('--api-key-index', type=int, help='Override api-key-index credential file')
    parser.add_argument('--base-url', default='https://mainnet.zklighter.elliot.ai')
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check', action='store_true',
                      help='Read-only: signal + market (+ account when credentials exist), no orders')
    mode.add_argument('--live', action='store_true', help='Enable real orders on Lighter')
    args = parser.parse_args()
    bot = Bot(args)
    if args.check:
        try:
            bot.run_once(check=True)
        finally:
            close = getattr(bot.client, 'close', None)
            if close:
                close()
        return
    observe_first = True
    while True:
        try:
            if observe_first:
                bot.run_once(check=True)
                # Pre-set isolated leverage once so the first entry path
                # does not pay for it; failure here retries next loop.
                bot.client.set_leverage(bot.leverage, isolated=True)
                bot._leverage_set = True
                observe_first = False
            else:
                bot.run_once()
        except Exception as error:
            print(f'{now()} {error}', flush=True)
            try:
                bot.status('Needs attention', str(error))
            except Exception:
                pass
            # Back off with jitter on errors (e.g. 429s) instead of
            # hammering the APIs at the normal loop cadence.
            time.sleep(LOOP_SECONDS + random.uniform(0, LOOP_SECONDS))
            continue
        time.sleep(LOOP_SECONDS)


if __name__ == '__main__':
    main()
