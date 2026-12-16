"""Signal logic: Heikin-Ashi
EMA21 bands, 2-candle confirmation, 1h short-exit gate, reversal deferral,
UT Bot 2026 30m dual-engine timing. Asset-agnostic; fed Aster BTCUSDT candles."""
from dataclasses import dataclass, replace
from itertools import groupby
from statistics import mean, pstdev
STEP = 900_000
@dataclass
class Setup:
    bar: int
    extreme: float
    trigger: float
    rsi: float

def average(old, value, period, wilder=False):
    if old is None:
        return value
    weight = 1 / period if wilder else 2 / (period + 1)
    return old + weight * (value - old)

def higher_trend(candles, step):
    size = 16 * step
    trend = {}
    ema = None
    for slot, group in groupby(candles, lambda candle: (candle.time - 1) // size):
        rows = list(group)
        end = (slot + 1) * size
        if [row.time for row in rows] != list(range(end - size + step, end + step, step)):
            continue
        close = rows[-1].close
        ema = average(ema, close, 50)
        trend[end] = (close > ema) - (close < ema)
    return trend

def reversal_signals(candles, step):
    """Yield timestamp and confirmed long/short flags using closed OHLCV only."""
    regimes = higher_trend(candles, step)
    higher_step = 16 * step
    previous = None
    esa = deviation = wave = fast = slow = atr = gain = loss = rsi_average = None
    plus = minus = adx = smooth_flow = None
    waves, rsis, flows = [], [], []
    armed = [None, None]
    last_pivot = [None, None]
    divergence_bar = [None, None]
    for i, candle in enumerate(candles):
        before = previous or candle
        previous = candle
        hlc = (candle.high + candle.low + candle.close) / 3
        esa = average(esa, hlc, 9)
        deviation = average(deviation, abs(hlc - esa), 9)
        wave = average(wave, (hlc - esa) / (.015 * deviation) if deviation else 0, 12)
        waves.append(wave)
        gain = average(gain, max(0, candle.close - before.close), 14, wilder=True)
        loss = average(loss, max(0, before.close - candle.close), 14, wilder=True)
        rsi = 100 * gain / (gain + loss) if gain + loss else 50
        rsis.append(rsi)
        rsi_average = average(rsi_average, rsi, 5)
        atr = average(atr, max(candle.high - candle.low, abs(candle.high - before.close),
                               abs(candle.low - before.close)), 14, wilder=True)
        up, down = candle.high - before.high, before.low - candle.low
        plus = average(plus, up if up > max(0, down) else 0, 14, wilder=True)
        minus = average(minus, down if down > max(0, up) else 0, 14, wilder=True)
        adx = average(adx, 100 * abs(plus - minus) / (plus + minus) if plus + minus else 0, 14, wilder=True)
        fast = average(fast, candle.close, 9)
        slow = average(slow, candle.close, 21)
        candle_range = max(candle.high - candle.low, 1e-12)
        flows.append(candle.volume * (2 * candle.close - candle.high - candle.low) / candle_range)
        if i < 20:
            continue
        recent = candles[i - 19:i + 1]
        volume = sum(row.volume for row in recent)
        old_flow = smooth_flow
        smooth_flow = average(smooth_flow, sum(flows[-20:]) / volume if volume else 0, 3)
        flow_up = old_flow is not None and smooth_flow > old_flow
        flow_down = old_flow is not None and smooth_flow < old_flow
        wave_signal = sum(waves[-3:]) / 3
        wt_up = wave > max(wave_signal, waves[-2])
        wt_down = wave < min(wave_signal, waves[-2])
        rel_volume = candle.volume * 20 / volume if volume else 0
        htf = regimes.get((candle.time - step) // higher_step * higher_step, 0)
        trend = 0
        if adx >= 20:
            if htf == 1 and fast > slow and candle.close > slow and plus > minus:
                trend = 1
            elif htf == -1 and fast < slow and candle.close < slow and minus > plus:
                trend = -1
        closes = [row.close for row in recent]
        center, sd = mean(closes), pstdev(closes)
        low_band, high_band = center - 2 * sd, center + 2 * sd
        prior = candles[i - 20:i]
        support, resistance = min(row.low for row in prior), max(row.high for row in prior)
        micro = (max(row.high for row in prior[-2:]), min(row.low for row in prior[-2:]))
        extremes, breaks = (candle.low, candle.high), (candle.high, candle.low)
        exhausted = (wave <= -55 and (rsi <= 35 or candle.low <= low_band or candle.low < support < candle.close),
                     wave >= 55 and (rsi >= 65 or candle.high >= high_band or candle.high > resistance > candle.close))

        for j, side in enumerate((1, -1)):
            neighborhood = candles[i - 4:i + 1]
            prices = [row.low if side > 0 else row.high for row in neighborhood]
            if all(side * prices[2] < side * level for k, level in enumerate(prices) if k != 2):
                last = last_pivot[j]
                pivot_rsi = rsis[i - 2]
                if last and side * (prices[2] - last[0]) < 0 and side * (pivot_rsi - last[1]) > 1:
                    divergence_bar[j] = i
                last_pivot[j] = (prices[2], pivot_rsi)
            if armed[j] and i - armed[j].bar > 18:
                armed[j] = None

        for j, side in enumerate((1, -1)):
            if exhausted[j] and not armed[j]:
                armed[j] = Setup(i, extremes[j], breaks[j], rsi)
                armed[1 - j] = None
            if armed[j] and side * (extremes[j] - armed[j].extreme) < 0:
                armed[j] = Setup(i, extremes[j], breaks[j], rsi)

        confirmed = []
        for j, side in enumerate((1, -1)):
            setup = armed[j]
            wt = (wt_up, wt_down)[j]
            flow = (flow_up, flow_down)[j]
            rsi_recovery = bool(setup and side * (rsi - rsi_average) > 0 and side * (rsi - setup.rsi) > 2)
            close_strength = candle.close - candle.low if side > 0 else candle.high - candle.close
            recent_div = divergence_bar[j] is not None and i - divergence_bar[j] <= 8
            inside_band = candle.close > low_band if side > 0 else candle.close < high_band
            score = sum((wt, rsi_recovery, flow, recent_div, close_strength / candle_range >= .65,
                         rel_volume >= 1, inside_band))
            countertrend = trend == -side
            confirmed.append(bool(setup and i > setup.bar and side * (candle.close - setup.extreme) >= atr * .40
                                  and side * (candle.close - setup.trigger) > 0 and side * (candle.close - micro[j]) > 0
                                  and wt and side * (candle.close - candle.open) > 0 and score >= 4 + countertrend
                                  and (not countertrend or rsi_recovery and flow)))
        yield candle.time, tuple(confirmed)
@dataclass(frozen=True)
class Candle:
    time: int
    open: float
    high: float
    low: float
    close: float
    volume: float

@dataclass(frozen=True)
class Signal:
    time: int
    upper: float
    lower: float
    upper_change: float
    lower_change: float
    band: int
    side: int
    action: str
    short_exit_confirmed: bool = False
    allow_open: bool = True
    deferred_from: int | None = None
    ut_side: int = 0


def desired_side(point):
    """Position the strategy wants: the EMA trend side, but only while the UT Bot
    30m timing agrees with it; flat on countertrend bounces."""
    return point.side if point.side and point.side == point.ut_side else 0


def _atr_series(candles, period):
    trs = []
    for i, candle in enumerate(candles):
        previous_close = candles[i - 1].close if i else candle.close
        trs.append(max(candle.high - candle.low, abs(candle.high - previous_close),
                       abs(candle.low - previous_close)))
    if period == 1:
        return trs
    if len(candles) < period:
        return [None] * len(candles)
    out = [None] * len(candles)
    value = sum(trs[:period]) / period
    out[period - 1] = value
    for i in range(period, len(candles)):
        value = (value * (period - 1) + trs[i]) / period
        out[i] = value
    return out


def ut_bot_series(candles):
    """UT Bot 2026 state (1 long, -1 short, 0 warming up) per closed 15m candle.

    Dual engine on 30m candles aggregated from the 15m ones: the buy side trails
    with Key 2 / ATR 300, the sell side with Key 2 / ATR 1. The state persists
    until the close crosses the trailing line; it needs 300 closed 30m candles
    (600 of 15m) before the first state exists.
    """
    half_hour = []
    for i in range(1, len(candles)):
        if candles[i].time % (2 * STEP) == 0 and candles[i].time - candles[i - 1].time == STEP:
            a, b = candles[i - 1], candles[i]
            half_hour.append(Candle(b.time, a.open, max(a.high, b.high),
                                    min(a.low, b.low), b.close, a.volume + b.volume))
    buy, sell = _atr_series(half_hour, 300), _atr_series(half_hour, 1)
    state, stop, states = 0, None, {}
    for i, candle in enumerate(half_hour):
        if buy[i] is None:
            continue
        if state == 0:
            state, stop = 1, candle.close - 2 * sell[i]
        elif state == 1:
            stop = max(stop, candle.close - 2 * sell[i])
            if candle.close < stop:
                state, stop = -1, candle.close + 2 * buy[i]
        else:
            stop = min(stop, candle.close + 2 * buy[i])
            if candle.close > stop:
                state, stop = 1, candle.close - 2 * sell[i]
        states[candle.time] = state
    # Carry the last 30m state over the 15m candles that follow it.
    series, current = {}, 0
    for candle in candles:
        current = states.get(candle.time, current)
        series[candle.time] = current
    return series


def ut_bot_state(candles):
    """UT Bot 2026 state at the last closed candle (0 while warming up)."""
    if not candles:
        return 0
    return ut_bot_series(candles)[candles[-1].time]

def hourly_trend(candles):
    hour = 4 * STEP
    hourly = []
    for slot, group in groupby(candles, lambda candle: (candle.time - 1) // hour):
        rows = list(group)
        close_time = (slot + 1) * hour
        if [row.time for row in rows] == list(range(close_time - 3 * STEP, close_time + STEP, STEP)):
            hourly.append(Candle(close_time, rows[0].open, max(row.high for row in rows),
                                 min(row.low for row in rows), rows[-1].close, sum(row.volume for row in rows)))
    return {point.time: point.side for point in ema_scalping(hourly)}

def ema_scalping(candles, confirmation_bars=1, require_market_close=False, *, trend_confirm_short_exit=False):
    points = []
    bands = []
    side = 0
    previous_band = streak = 0
    previous_open = previous_close = None
    upper = lower = None
    hour = 4 * STEP
    hourly_side = hourly_trend(candles) if trend_confirm_short_exit else {}
    for candle in candles:
        close = (candle.open + candle.high + candle.low + candle.close) / 4
        opening = (candle.open + candle.close) / 2 if previous_open is None else (previous_open + previous_close) / 2
        previous_open, previous_close = opening, close
        high, low = max(candle.high, opening, close), min(candle.low, opening, close)
        upper = high if upper is None else upper + (high - upper) / 11
        lower = low if lower is None else lower + (low - lower) / 11
        bands.append((upper, lower))
        if len(bands) <= 22:
            continue
        up, down = upper - bands[-23][0], lower - bands[-23][1]
        band = 1 if close > upper and up > 0 and down > 0 else -1 if close < lower and up < 0 and down < 0 else 0
        if require_market_close and (band > 0 and candle.close <= upper or band < 0 and candle.close >= lower):
            band = 0
        confirmed = (band > 0 and hourly_side.get(candle.time // hour * hour) == 1
                     and candle.close > max(upper, candle.open))
        if trend_confirm_short_exit and side < 0 and band > 0 and not confirmed:
            band = 0
        streak = streak + 1 if band and band == previous_band else 1
        previous_band = band
        action = ""
        if band and band != side and streak >= confirmation_bars:
            action = ("FS / AL" if side < 0 else "AL") if band > 0 else ("FL / AS" if side > 0 else "AS")
            side = band
        points.append(Signal(candle.time, upper, lower, up, down, band, side, action, confirmed))
    return points

def defer_conflicting_entries(candles, points):
    """Keep EMA exits and wait out a fresh, confirmed opposing reversal before entering."""
    reversals = dict(reversal_signals(candles, STEP))
    recent = [None, None]
    deferred_from = eligible_at = None
    for point in points:
        for j, confirmed in enumerate(reversals.get(point.time, ())):
            if confirmed:
                recent[j] = point.time
        if point.action:
            opposite_at = recent[point.side > 0]
            deferred_from = eligible_at = None
            if opposite_at is not None and point.time - opposite_at < 5 * STEP:
                deferred_from, eligible_at = point.time, opposite_at + 5 * STEP
                yield replace(point, action="FS" if point.side > 0 else "FL", allow_open=False)
                continue
        elif eligible_at is not None and point.time >= eligible_at:
            origin = deferred_from
            deferred_from = eligible_at = None
            if point.band == point.side:
                yield replace(point, action="AL" if point.side > 0 else "AS", deferred_from=origin)
                continue
        elif eligible_at is not None:
            # Still inside the deferral window: exits stand, but no entry yet.
            yield replace(point, allow_open=False)
            continue
        yield point
