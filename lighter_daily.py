"""Data for the daily report page: trades, EMA signals and P&L per São Paulo day.

Run by the 30-minute report job. The page itself (report_web/) is static; this script only
writes JSON next to it:

    OUT/summary.json            every day's totals, current status
    OUT/day/YYYY-MM-DD.json     one day's candles, EMA signals and events

Only today's and yesterday's day files are rewritten (plus any missing ones). An archive keeps
the bot's EMA signal per closed 15m candle.

There is no chain or gas bookkeeping: Lighter
charges no trading fees, and the bot records each close's realized P&L (pnl_usdc, with a
verified flag) directly in its state history. Daily P&L is the sum of verified closes.

    python lighter_daily.py --status lighter-status.json --state lighter-state.json \
        --archive ARCHIVE_DIR --out OUT_DIR
"""
import argparse
import json
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.request import urlopen
from zoneinfo import ZoneInfo

from dataclasses import replace

from lighter_signals import (Candle, STEP, Signal, defer_conflicting_entries, desired_side,
                             ema_scalping, ut_bot_series)

ZONE = ZoneInfo('America/Sao_Paulo')
WINDOW = 500            # the bot computes each signal from exactly 500 closed candles
BACKFILL_DAYS = 7
KEEP_DAYS = 120
NOTES = dict(signals='Sinais EMA não atualizados nesta execução: {}')
DAY_FORMAT = 1          # bump to rewrite every stored day file once after a format change
# Signals and report candles come from Aster; trading is on Lighter.
KLINES = 'https://fapi.asterdex.com/fapi/v3/klines?symbol=BTCUSDT&interval=15m&limit={}'


def load_json(path, default):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return default


def save_json(path, value):
    path = Path(path)
    temp = path.with_name(path.name + '.tmp')
    temp.write_text(json.dumps(value, separators=(',', ':'), ensure_ascii=False), encoding='utf-8')
    temp.replace(path)


def fetch_candles(limit, end_time=None):
    """Closed 15m candles, paginating backwards with endTime past Aster's page size.

    The UT Bot timing needs ~1300 candles of warmup before the archived window,
    so a backfill asks for more than one 1500-candle page.
    """
    rows, remaining = [], limit
    while remaining > 0:
        url = KLINES.format(min(1500, remaining))
        if end_time is not None:
            url += f'&endTime={end_time}'
        with urlopen(url, timeout=15) as response:
            batch = json.load(response)
        if not batch:
            break
        rows = batch + rows
        remaining -= len(batch)
        end_time = batch[0][0] - 1
        if len(batch) < 2:
            break
    cutoff = int(time.time() * 1000) // STEP * STEP
    candles = [Candle(row[6] + 1, *map(float, row[1:6])) for row in rows if row[6] + 1 <= cutoff]
    candles = sorted({candle.time: candle for candle in candles}.values(), key=lambda c: c.time)
    if any(b.time - a.time != STEP for a, b in zip(candles, candles[1:])):
        raise RuntimeError('15-minute candle history has gaps')
    return candles


def bot_signal(window, ut_side=0):
    """Exactly the bot's rule: EMA confirm-2 over 500 closed candles, UT timing attached."""
    point = list(defer_conflicting_entries(window, ema_scalping(
        window, confirmation_bars=2, trend_confirm_short_exit=True)))[-1]
    return replace(point, ut_side=ut_side) if isinstance(point, Signal) else point


def update_signals(archive, candles, now_ms):
    """Archive the bot's signal for every closed candle not seen yet (within the backfill)."""
    start = now_ms - BACKFILL_DAYS * 86_400_000
    ut = ut_bot_series(candles)   # one pass over the whole history, warmup included
    added = 0
    for i in range(WINDOW - 1, len(candles)):
        candle = candles[i]
        if str(candle.time) in archive or candle.time < start:
            continue
        point = bot_signal(candles[i - WINDOW + 1:i + 1], ut.get(candle.time, 0))
        archive[str(candle.time)] = dict(side=point.side, action=point.action, allow=point.allow_open,
                                         ut=getattr(point, 'ut_side', 0),
                                         desired=desired_side(point) if isinstance(point, Signal) else point.side,
                                         close=candle.close, high=candle.high, low=candle.low)
        added += 1
    return added


def local(stamp):
    try:
        return datetime.fromisoformat(stamp).astimezone(ZONE)
    except (TypeError, ValueError):
        return None


def day_of_ms(ms):
    return datetime.fromtimestamp(ms / 1000, ZONE).date()


def number(value):
    """A plain JSON number as float, or None (bools and old/missing fields included)."""
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def verified(close):
    """A close counts only when the bot verified it and recorded its realized P&L."""
    return bool(close.get('verified') and number(close.get('pnl_usdc')) is not None)


def event(row):
    """One history row in page units (USDC/USD floats, BTC size), or None."""
    if not isinstance(row, dict):
        return None
    when = local(row.get('time'))
    kind = row.get('kind')
    if when is None or kind not in ('open', 'close'):
        return None
    out = dict(kind=kind, t=when.isoformat(timespec='seconds'),
               long=bool(row.get('long')), price=number(row.get('price')),
               size=number(row.get('size')), margin=number(row.get('margin')),
               reason=row.get('reason'), fee=0.0)   # Lighter trading fees are zero
    if kind == 'close':
        ok = verified(row)
        out.update(verified=ok, pnl=number(row.get('pnl_usdc')) if ok else None)
    return when.date(), out


def current(status):
    """The status JSON the bot writes, normalized for the page; missing fields stay None."""
    if not isinstance(status, dict) or not status:
        return None
    pos = status.get('position') if isinstance(status.get('position'), dict) else None
    price = number(status.get('price'))
    leverage = number(status.get('leverage'))
    position = None
    unreal = None
    if pos:
        entry = number(pos.get('entry_price'))
        if entry is None:
            entry = number(pos.get('price'))       # tolerate the old field name
        position = dict(long=bool(pos.get('long')), size=number(pos.get('size')),
                        margin=number(pos.get('margin')), leverage=leverage, entry=entry)
        if price and entry:
            sign = 1 if position['long'] else -1
            if position['size']:
                unreal = position['size'] * (price - entry) * sign
            elif position['margin'] and leverage:
                unreal = position['margin'] * leverage * (price / entry - 1) * sign
    stop = status.get('stop') if isinstance(status.get('stop'), dict) else None
    return dict(updated=status.get('updated'), phase=status.get('phase'), error=status.get('error'),
                bot=status.get('bot'), paused=bool(status.get('paused')),
                trend=status.get('trend'), ut_side=status.get('ut_side'), desired=status.get('desired'),
                entry_block=status.get('entry_block'),
                price=price, usdc=number(status.get('usdc')),
                margin=number(status.get('margin')), margin_pct=number(status.get('margin_pct')),
                next_margin=number(status.get('next_margin')), leverage=leverage,
                stop_bps=number(status.get('stop_bps')),
                breakeven_bps=number(status.get('breakeven_bps')),
                trail_bps=number(status.get('trail_bps')),
                position=position, unrealized=unreal,
                # Fees are zero on Lighter, so the estimate is the price P&L itself
                # (funding is not included).
                open_fee=0.0, estimate=unreal,
                stop=number(stop.get('trigger_price')) if stop and pos else None,
                stop_phase=stop.get('phase') if stop else None,
                stop_best_price=number(stop.get('best_price')) if stop else None,
                stop_detail=stop, reversal=status.get('reversal'),
                last_open=status.get('last_open'), last_close=status.get('last_close'))


def build(status, state, archive_dir, out_dir, candles=None, now=None, fetch=True):
    now = now or datetime.now(timezone.utc)
    archive_dir, out_dir = Path(archive_dir), Path(out_dir)
    (out_dir / 'day').mkdir(parents=True, exist_ok=True)
    archive_dir.mkdir(parents=True, exist_ok=True)
    signals = load_json(archive_dir / 'signals.json', {})
    notes = []
    try:
        if candles is None and fetch:
            newest = max(map(int, signals), default=0)
            missing = (int(now.timestamp() * 1000) - newest) // STEP if newest else BACKFILL_DAYS * 96
            # EMA window + new candles + UT warmup before the oldest archived one.
            candles = fetch_candles(min(2600, max(2000, WINDOW + max(int(missing), 1) + 1302)))
        if candles:
            update_signals(signals, candles, int(now.timestamp() * 1000))
    except Exception as error:   # stale signals beat no report
        notes.append(dict(code='signals', detail=str(error)))
    keep = int((now - timedelta(days=KEEP_DAYS)).timestamp() * 1000)
    signals = {t: s for t, s in signals.items() if int(t) >= keep}
    save_json(archive_dir / 'signals.json', signals)
    note = '; '.join(NOTES[n['code']].format(n['detail']) for n in notes) or None   # legacy, Portuguese

    history = (state or {}).get('history') or (status or {}).get('history') or []
    by_day = {}
    for row in history:
        item = event(row)
        if item:
            day, out = item
            by_day.setdefault(day, []).append(out)

    candles_by_day = {}
    for t in sorted(map(int, signals)):
        candles_by_day.setdefault(day_of_ms(t), []).append(dict(t=t, **signals[str(t)]))

    today = now.astimezone(ZONE).date()
    first = min(list(by_day) + list(candles_by_day) + [today])
    days = [first + timedelta(days=n) for n in range((today - first).days + 1)]
    rewrite = load_json(archive_dir / 'format.json', {}).get('day') != DAY_FORMAT
    summary, weeks, total = [], {}, 0.0
    for day in days:
        events = sorted(by_day.get(day, []), key=lambda e: e['t'])
        bars = candles_by_day.get(day, [])
        closes = [e for e in events if e['kind'] == 'close']
        pnl = sum(e['pnl'] for e in closes if e['verified'])
        total += pnl
        row = dict(day=day.isoformat(), pnl=round(pnl, 8), cumulative=round(total, 8),
                   closes=sum(e['verified'] for e in closes),
                   unverified=sum(not e['verified'] for e in closes),
                   opens=sum(e['kind'] == 'open' for e in events),
                   fees=0.0,   # Lighter charges no trading fees; kept so the page can say so
                   flips=sum(bool(b['action']) for b in bars),
                   end_side=bars[-1]['side'] if bars else None,
                   end_ut=bars[-1].get('ut') if bars else None,
                   end_desired=bars[-1].get('desired') if bars else None,
                   has_signals=bool(bars))
        summary.append(row)
        week = weeks.setdefault(day - timedelta(days=day.weekday()), dict(
            start=(day - timedelta(days=day.weekday())).isoformat(), days=0, pnl=0.0, fees=0.0,
            opens=0, closes=0, unverified=0))
        week['days'] += 1
        for key in ('pnl', 'fees', 'opens', 'closes', 'unverified'):
            week[key] += row[key]
        path = out_dir / 'day' / f'{day.isoformat()}.json'
        if rewrite or day >= today - timedelta(days=1) or not path.exists():
            save_json(path, dict(day=day.isoformat(), candles=bars, events=events))
    for week in weeks.values():
        week['after_fees'] = week['pnl'] - week['fees']
        for key, value in week.items():
            if isinstance(value, float):
                week[key] = round(value, 10)
    save_json(archive_dir / 'format.json', dict(day=DAY_FORMAT))
    save_json(out_dir / 'summary.json', dict(
        generated=now.astimezone(ZONE).isoformat(timespec='seconds'), today=today.isoformat(),
        note=note, notes=notes, now=current(status),
        days=summary, weeks=[weeks[k] for k in sorted(weeks)]))
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    # Defaults match the btclighter service install; the report job passes explicit paths.
    parser.add_argument('--status', default='/opt/btclighter/lighter-status.json')
    parser.add_argument('--state', default='/opt/btclighter/lighter-state.json')
    parser.add_argument('--archive', default='/opt/btclighter/report-archive')
    parser.add_argument('--out', default='/opt/btclighter/report')
    parser.add_argument('--no-fetch', action='store_true', help='Do not download candles')
    args = parser.parse_args()
    build(load_json(args.status, None), load_json(args.state, None) if args.state else None,
          args.archive, args.out, fetch=not args.no_fetch)


if __name__ == '__main__':
    main()
