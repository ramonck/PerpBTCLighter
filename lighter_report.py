"""Plain-text status report: lighter_report.py STATUS_JSON OUT_TXT.

Text report for the bot. Lighter has no
gas and no trading fees, and closes carry their realized P&L (pnl_usdc) in the bot's own
history. Old or missing status fields are shown as unavailable, never a crash.
"""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

src, dest = map(Path, sys.argv[1:])
zone = ZoneInfo('America/Sao_Paulo')
now = datetime.now(timezone.utc)
HEADER = 'perpbtclighter | Lighter BTC/USDC perpetual'
if not src.exists():
    dest.write_text(HEADER + '\n'
                    f'Report generated: {now.astimezone(zone).isoformat(timespec="seconds")}\n'
                    'Status: waiting for first bot update\n')
    sys.exit(0)
state = json.loads(src.read_text())
if not isinstance(state, dict):
    state = {}


def number(value):
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def money(value, places=4):
    value = number(value)
    return 'unavailable' if value is None else f'{value:.{places}f}'


def side_name(value):
    return {1: 'LONG', -1: 'SHORT', 0: 'FLAT'}.get(value, 'Unavailable')


try:
    updated = datetime.fromisoformat(state['updated'])
    age = int((now - updated).total_seconds())
    updated_line = (f'Bot status updated (São Paulo): '
                    f'{updated.astimezone(zone).isoformat(timespec="seconds")}')
except (KeyError, TypeError, ValueError):
    age = None
    updated_line = 'Bot status updated (São Paulo): unavailable'
phase = state.get('phase') or 'unavailable'
out = [HEADER,
       f'Report generated (São Paulo): {now.astimezone(zone).isoformat(timespec="seconds")}',
       updated_line,
       f'Status: {phase}' if age is not None and age <= 90
       else f'Status: stale ({age}s) | last reported {phase}' if age is not None
       else f'Status: {phase} (update time unavailable)']
margin, leverage = number(state.get('margin')), number(state.get('leverage'))
if margin is not None or leverage is not None:
    line = f'Configured margin: {money(margin)} USDC'
    if number(state.get('margin_pct')) is not None:
        line += f' ({state["margin_pct"]:g}% of free balance)'
    if number(state.get('next_margin')) is not None:
        line += f' | next entry margin: {money(state["next_margin"])} USDC'
    if leverage is not None:
        line += f' | leverage: {leverage:g}x'
    out.append(line)
out.append(f'EMA trend: {side_name(state.get("trend"))}')
if state.get('ut_side') is not None or state.get('desired') is not None:
    out.append(f'UT Bot 30m: {side_name(state.get("ut_side"))} | '
               f'desired: {side_name(state.get("desired"))}')
if block := state.get('entry_block'):
    if isinstance(block, dict):
        out.append(f'Entry block: {"LONG" if block.get("side") == 1 else "SHORT"} '
                   f'({block.get("reason", "stop")}) until the signal resets')
    else:
        out.append(f'Entry block: {block}')
if state.get('paused'):
    out.append('Paused: new entries are paused (manual resume from the report page)')
if state.get('error'):
    out.append(f'Detail: {state["error"]}')
if number(state.get('usdc')) is not None:
    out.append(f'Free USDC balance: {money(state["usdc"], 8)}')
pos = state.get('position') if isinstance(state.get('position'), dict) else None
price = number(state.get('price'))
if age is None or age > 90:
    out.append('Position: not verified now (last observation may be outdated)')
    pos = None
    observed = False
else:
    observed = True
if pos:
    entry = number(pos.get('entry_price'))
    if entry is None:
        entry = number(pos.get('price'))
    size, pos_margin = number(pos.get('size')), number(pos.get('margin'))
    notional = size * entry if size and entry else (
        pos_margin * leverage if pos_margin and leverage else None)
    out.append(f'Position: {"LONG" if pos.get("long") else "SHORT"} | '
               f'size {size:g} BTC | margin {money(pos_margin)} USDC'
               + (f' | notional {notional:.4f} USDC' if notional is not None else '')
               if size is not None else
               f'Position: {"LONG" if pos.get("long") else "SHORT"} | margin {money(pos_margin)} USDC')
    out.append(f'Entry: {money(entry, 2)} USD')
    if price and entry:
        sign = 1 if pos.get('long') else -1
        gross = size * (price - entry) * sign if size else (
            notional * (price / entry - 1) * sign if notional else None)
        if gross is not None:
            out.append(f'Price: {money(price, 2)} USD | estimated unrealized P&L: {gross:+.4f} USDC'
                       ' (Lighter fees are zero; funding not included)')
elif observed:
    out.append('Position: FLAT (no open Lighter BTC position)')
if reversal := state.get('reversal'):
    if isinstance(reversal, dict):
        target = 'LONG' if reversal.get('side') == 1 else 'SHORT'
        line = f'EMA reversal in progress: close first, then open {target} only after the close settles'
        if number(reversal.get('signal_time')) is not None:
            line += (f' | signal candle closed '
                     f'{datetime.fromtimestamp(reversal["signal_time"] / 1000, zone).isoformat()}')
        out.append(line)
stop = state.get('stop') if isinstance(state.get('stop'), dict) else None
if stop:
    label = 'Stop' if pos else 'Last tracked stop (not necessarily active)'
    line = f'{label}: {money(stop.get("trigger_price"), 2)} USD'
    if stop.get('phase'):
        line += f' | phase: {stop["phase"]}'
    if number(stop.get('best_price')) is not None:
        line += f' | best price: {money(stop["best_price"], 2)} USD'
    if stop.get('order_index') is not None:
        line += f' | order {stop["order_index"]}'
    out.append(line)
bps = [(name, state.get(key)) for name, key in
       (('stop', 'stop_bps'), ('breakeven', 'breakeven_bps'), ('trail', 'trail_bps'))]
if any(number(value) is not None for _, value in bps):
    out.append('Stop settings (bps): ' + ' | '.join(
        f'{name} {value:g}' for name, value in bps if number(value) is not None))


def local(stamp):
    """Show a stored UTC timestamp in São Paulo time, like the report header."""
    try:
        return datetime.fromisoformat(stamp).astimezone(zone).isoformat(timespec='seconds')
    except (TypeError, ValueError):
        return 'time unknown'


def verified(close):
    """A close is verified only when the bot recorded its realized P&L as verified."""
    return bool(close.get('verified') and number(close.get('pnl_usdc')) is not None)


def describe_close(close, indent=''):
    if verified(close):
        return [f'{indent}CLOSED | {local(close.get("time"))} | {close.get("reason", "reason unknown")}',
                f'{indent}  Exit: {money(close.get("price"), 2)} USD',
                f'{indent}  Realized P&L: {close["pnl_usdc"]:+.8f} USDC (fees are zero on Lighter)']
    return [f'{indent}CLOSE UNVERIFIED | {local(close.get("time"))} | '
            f'{close.get("reason", "reason unknown")}',
            f'{indent}  Realized P&L: not verified']


# One line set per tracked trade, newest first: OPEN, CLOSED or CLOSE UNVERIFIED.
# History has no transaction ids on Lighter, so a close pairs with the newest unmatched open.
history = [row for row in (state.get('history') or []) if isinstance(row, dict)]
for key in ('last_open', 'last_close'):
    row = state.get(key)
    if isinstance(row, dict) and row.get('time') and not any(
            old.get('kind') == row.get('kind') and old.get('time') == row.get('time') for old in history):
        history.append(row)
history.sort(key=lambda row: row.get('time', ''))
trades, unmatched = [], []
for row in history:
    if row.get('kind') == 'open':
        unmatched.append(row)
    elif row.get('kind') == 'close':
        trades.append((unmatched.pop() if unmatched else None, row))
trades.extend((row, None) for row in unmatched)
trades.sort(key=lambda trade: (trade[1] or trade[0]).get('time', ''), reverse=True)
out.append('Lighter trades tracked by the bot (newest first):' if trades else
           'Lighter trades: no tracked trade in bot history')
opened = state.get('last_open') or {}
for entry, close in trades:
    side = '' if not entry or 'long' not in entry else (' LONG' if entry['long'] else ' SHORT')
    opening = f'opened {local(entry.get("time"))}' if entry else 'opening not in recent history'
    if entry and number(entry.get('size')) is not None:
        opening += f' | size {entry["size"]:g} BTC | entry {money(entry.get("price"), 2)} USD'
    if close:
        lines = describe_close(close, '  ')
        lines[0] += f' |{side} {opening}'
        out.extend(lines)
    elif entry.get('time') == opened.get('time') and pos:
        out.append(f'  OPEN |{side} {opening}')
    elif entry.get('time') == opened.get('time') and not observed:
        out.append(f'  OPEN (position not verified now) |{side} {opening}')
    else:
        out.append(f'  CLOSE UNVERIFIED |{side} {opening}')
        out.append('    Position is gone but no close event was recorded; realized P&L not verified')
dest.write_text('\n'.join(out) + '\n')
