'use strict';
// perpbtclighter daily report: a static page that renders summary.json and day/YYYY-MM-DD.json.
// Data is only ever inserted as text (textContent / SVG attributes), never as HTML.

const SVGNS = 'http://www.w3.org/2000/svg';
const SIDE = { '1': 'LONG', '-1': 'SHORT' };
const TZ = 'America/Sao_Paulo';
const REDUCED = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
const loc = () => LOCALES[LANG];
// The stop may arrive flattened by lighter_daily (stop/stop_phase/stop_best_price) or as the
// bot's raw object; old summaries may lack it entirely. Normalize without crashing.
function stopInfo(now) {
  if (!now) return {};
  const raw = now.stop_detail || (now.stop && typeof now.stop === 'object' ? now.stop : null);
  return {
    price: typeof now.stop === 'number' ? now.stop : raw ? raw.trigger_price : null,
    phase: now.stop_phase || (raw && raw.phase) || null,
    best: now.stop_best_price ?? (raw ? raw.best_price : null),
  };
}
function entryBlockText(block) {
  if (!block) return '';
  if (typeof block === 'string') return block;
  if (typeof block === 'object') {
    const side = block.side === 1 ? 'LONG' : block.side === -1 ? 'SHORT' : '';
    return [side, block.reason].filter(Boolean).join(' · ') || 'stop';
  }
  return String(block);
}
const sideLabel = (v) => (v === 1 || v === '1' ? 'LONG' : v === -1 || v === '-1' ? 'SHORT' : v === 0 || v === '0' ? 'FLAT' : '—');
const $ = (id) => document.getElementById(id);
let summary = null;
let refreshing = false;

// ---------- helpers ----------
function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === 'class') node.className = v;
    else if (k === 'style') node.setAttribute('style', v);
    else if (v !== undefined && v !== null) node.setAttribute(k, v);
  }
  for (const child of children) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}
function svg(tag, attrs = {}) {
  const node = document.createElementNS(SVGNS, tag);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
  return node;
}
function num(value, places = 2, sign = false) {
  if (value === null || value === undefined || Number.isNaN(value)) return '—';
  const text = Math.abs(value).toLocaleString(loc(), { minimumFractionDigits: places, maximumFractionDigits: places });
  if (sign) return (value > 0 ? '+' : value < 0 ? '−' : '') + text;
  return (value < 0 ? '−' : '') + text;
}
const tone = (v) => (v > 0 ? 'pos' : v < 0 ? 'neg' : 'flat');
const hm = (date) => date.toLocaleTimeString(loc(), { timeZone: TZ, hour: '2-digit', minute: '2-digit' });
// A São Paulo calendar day as a [start, end) pair of epoch ms (no DST in Brazil since 2019: UTC−3).
function dayRange(day) {
  const start = Date.parse(`${day}T00:00:00-03:00`);
  return [start, start + 86400000];
}
function dayTitle(day) {
  const [y, m, d] = day.split('-').map(Number);
  return new Date(Date.UTC(y, m - 1, d, 12)).toLocaleDateString(loc(),
    { timeZone: 'UTC', weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' });
}
const short = (day) => (LANG === 'en' ? `${day.slice(5, 7)}/${day.slice(8, 10)}` : `${day.slice(8, 10)}/${day.slice(5, 7)}`);
const full = (day) => `${short(day)}/${day.slice(0, 4)}`;
const tip = $('tip');
function showTip(text, event) {
  tip.textContent = text;
  tip.hidden = false;
  const x = Math.min(event.clientX + 14, window.innerWidth - tip.offsetWidth - 8);
  tip.style.left = `${x}px`;
  tip.style.top = `${event.clientY + 14}px`;
}
const hideTip = () => { tip.hidden = true; };

async function getJSON(path) {
  const response = await fetch(path, { cache: 'no-store' });
  if (!response.ok) throw new Error(`${path}: HTTP ${response.status}`);
  return response.json();
}

// Animated counter: counts from the previously shown value (or 0) to the new one.
function countUp(node, value, format) {
  if (value === null || value === undefined || Number.isNaN(value) || REDUCED) {
    node.textContent = format(value);
    node.dataset.value = value ?? '';
    return;
  }
  const from = Number(node.dataset.value) || 0;
  node.dataset.value = value;
  if (from === value) { node.textContent = format(value); return; }
  const start = performance.now(), dur = 750;
  const step = (now) => {
    const p = Math.min(1, (now - start) / dur);
    const eased = 1 - Math.pow(1 - p, 3);
    node.textContent = format(from + (value - from) * eased);
    if (p < 1 && Number(node.dataset.value) === value) requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}

// ---------- hero canvas: subtle price + bands motif ----------
function heroCanvas() {
  const canvas = $('hero-canvas');
  if (!canvas || REDUCED) return;
  const ctx = canvas.getContext('2d');
  let w = 0, h = 0, raf = 0, t0 = performance.now();
  const resize = () => {
    const r = canvas.parentElement.getBoundingClientRect();
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    w = r.width; h = r.height;
    canvas.width = w * dpr; canvas.height = h * dpr;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  };
  const price = (x, t) => 0.52
    + 0.16 * Math.sin(x * 4.1 + t * 0.00022)
    + 0.09 * Math.sin(x * 9.3 - t * 0.00037)
    + 0.05 * Math.sin(x * 21 + t * 0.00061);
  const draw = (now) => {
    if (document.visibilityState !== 'visible') { raf = requestAnimationFrame(draw); return; }
    const t = now - t0;
    ctx.clearRect(0, 0, w, h);
    const N = 140;
    // band shading between two offset curves, tinted by local slope
    for (let i = 0; i < N; i += 1) {
      const x0 = i / N, x1 = (i + 1) / N;
      const slope = price(x1, t) - price(x0, t);
      ctx.fillStyle = slope > 0.0012 ? 'rgba(77,163,255,.10)' : slope < -0.0012 ? 'rgba(255,107,108,.10)' : 'rgba(255,255,255,.03)';
      ctx.beginPath();
      ctx.moveTo(x0 * w, (price(x0, t) - 0.085) * h);
      ctx.lineTo(x1 * w, (price(x1, t) - 0.085) * h);
      ctx.lineTo(x1 * w, (price(x1, t) + 0.085) * h);
      ctx.lineTo(x0 * w, (price(x0, t) + 0.085) * h);
      ctx.closePath(); ctx.fill();
    }
    const line = (offset, style, width, dash) => {
      ctx.beginPath();
      ctx.setLineDash(dash || []);
      for (let i = 0; i <= N; i += 1) {
        const x = i / N;
        const px = x * w, py = (price(x, t) + offset) * h;
        if (i) ctx.lineTo(px, py); else ctx.moveTo(px, py);
      }
      ctx.strokeStyle = style; ctx.lineWidth = width; ctx.stroke();
      ctx.setLineDash([]);
    };
    line(-0.085, 'rgba(167,173,183,.28)', 1);
    line(0.085, 'rgba(167,173,183,.28)', 1);
    line(0.13, 'rgba(247,147,26,.5)', 1.6, [6, 6]);       // trailing stop motif
    line(0, 'rgba(242,244,248,.75)', 2);                    // price
    // playhead dot at the right edge
    const py = price(1, t) * h;
    ctx.beginPath(); ctx.arc(w - 3, py, 4, 0, Math.PI * 2);
    ctx.fillStyle = '#f7931a'; ctx.fill();
    ctx.beginPath(); ctx.arc(w - 3, py, 9 + 3 * Math.sin(t * 0.004), 0, Math.PI * 2);
    ctx.strokeStyle = 'rgba(247,147,26,.45)'; ctx.lineWidth = 1.6; ctx.stroke();
    raf = requestAnimationFrame(draw);
  };
  resize();
  window.addEventListener('resize', resize);
  raf = requestAnimationFrame(draw);
  return () => cancelAnimationFrame(raf);
}

// ---------- status pill + signal chips ----------
function renderStatus() {
  const pill = $('status-pill'), text = $('status-text'), chips = $('signal-chips');
  const now = summary && summary.now;
  chips.replaceChildren();
  if (!now) { pill.className = 'pill'; text.textContent = '—'; return; }
  const alert = now.phase === 'Needs attention' || Boolean(now.error);
  pill.className = `pill ${alert ? 'alert' : now.paused ? 'paused' : 'live'}`;
  text.textContent = alert ? t('status.alert')
    : now.paused ? t('status.paused')
      : now.position ? t('status.holding') : t('status.flat');
  for (const [key, value] of [['chip.ema', now.trend], ['chip.ut', now.ut_side], ['chip.desired', now.desired]]) {
    const side = sideLabel(value);
    chips.append(el('span', { class: `sig-chip ${side === 'LONG' ? 'long' : side === 'SHORT' ? 'short' : 'flat'}` },
      el('span', { class: 'k' }, t(key)), side));
  }
}

// ---------- position centerpiece + stop visualizer ----------
function renderPosition(isToday) {
  const box = $('position');
  const now = summary && summary.now;
  box.hidden = !(isToday && now);
  if (box.hidden) return;
  const p = now.position;
  box.replaceChildren();
  if (!p) {
    box.className = 'position card glass flat';
    const bits = [t('pos.flat.desired', { side: sideLabel(now.desired) })];
    if (now.paused) bits.push(t('pos.flat.paused'));
    if (now.entry_block) bits.push(t('pos.flat.block', { v: entryBlockText(now.entry_block) }));
    box.append(
      el('div', { class: 'pos-head' },
        el('span', { class: 'side-badge flat' }, t('pos.flat.title')),
        now.paused ? el('span', { class: 'chip paused' }, t('now.paused')) : null),
      el('p', { class: 'flat-msg' }, bits.join(' ')));
    return;
  }
  const stop = stopInfo(now);
  const entry = p.entry ?? p.entry_price;
  const mark = now.price;
  const shown = now.estimate ?? now.unrealized;
  box.className = `position card glass ${p.long ? 'long' : 'short'}`;
  const pnlValue = el('div', { class: `v ${tone(shown)}` });
  countUp(pnlValue, shown, (v) => `${num(v, 2, true)} USDC`);
  const head = el('div', { class: 'pos-head' },
    el('span', { class: `side-badge ${p.long ? 'long' : 'short'}` }, p.long ? '▲ LONG' : '▼ SHORT'),
    stop.phase ? el('span', { class: 'phase-chip' }, `${t('viz.phase')}: ${tmap('stopPhases', stop.phase)}`) : null,
    now.paused ? el('span', { class: 'chip paused' }, t('now.paused')) : null,
    el('div', { class: 'pos-pnl' }, el('div', { class: 'k' }, t('pos.unreal')), pnlValue));
  const meta = el('div', { class: 'pos-meta' });
  const addMeta = (label, value) => meta.append(el('div', { class: 'm' },
    el('span', { class: 'k' }, label), el('span', { class: 'v' }, value)));
  addMeta(t('pos.entry'), num(entry));
  addMeta(t('pos.mark'), num(mark));
  if (p.margin) addMeta(t('pos.margin'), `${num(p.margin)} USDC`);
  addMeta(t('pos.lev'), `${p.leverage ?? now.leverage ?? '—'}x`);
  if (p.size) addMeta(t('pos.size'), `${num(p.size, 5)} BTC`);
  if (shown !== null && shown !== undefined && p.margin) {
    addMeta('%', num(100 * shown / p.margin, 1, true));
  }
  box.append(head, meta);
  // Stop visualizer: horizontal price scale with entry / mark / stop / best markers.
  const points = [
    { key: 'stop', label: t('viz.stop'), value: stop.price, cls: 'stop', above: true },
    { key: 'entry', label: t('viz.entry'), value: entry, cls: 'entry', above: false },
    { key: 'best', label: t('viz.best'), value: stop.best, cls: 'best', above: true },
    { key: 'mark', label: t('viz.mark'), value: mark, cls: 'mark', above: false },
  ].filter((pt) => typeof pt.value === 'number' && Number.isFinite(pt.value));
  if (points.length >= 2 && stop.price) {
    const values = points.map((pt) => pt.value);
    let lo = Math.min(...values), hi = Math.max(...values);
    const pad = Math.max((hi - lo) * 0.18, hi * 0.0012);
    lo -= pad; hi += pad;
    const pct = (v) => Math.min(98, Math.max(2, ((v - lo) / (hi - lo)) * 100));
    const viz = el('div', { class: `viz ${p.long ? 'long' : 'short'}` });
    const track = el('div', { class: 'viz-track' });
    const from = Math.min(pct(stop.price), pct(mark)), width = Math.abs(pct(mark) - pct(stop.price));
    track.append(el('div', { class: 'viz-fill', style: `left:${from}%;width:${width}%` }));
    // Start markers at the stop, then glide to their places on the next frame.
    const markers = points.map((pt) => {
      const m = el('div', { class: `marker ${pt.cls} ${pt.above ? 'above' : 'below'}`,
        style: `left:${pct(stop.price)}%` },
        el('span', { class: 'tag' }, pt.label, el('b', {}, num(pt.value, pt.value >= 1000 ? 0 : 2))),
        el('i'));
      track.append(m);
      return [m, pct(pt.value)];
    });
    viz.append(track);
    const note = el('div', { class: 'viz-note' });
    if (mark) note.append(el('span', {}, t('viz.dist', { v: num(100 * Math.abs(mark - stop.price) / mark, 2) })));
    if (p.size && entry) {
      const locked = p.size * (stop.price - entry) * (p.long ? 1 : -1);
      note.append(el('span', { class: tone(locked) }, t('viz.locked', { v: num(locked, 2, true) })));
    }
    viz.append(note);
    box.append(viz);
    requestAnimationFrame(() => requestAnimationFrame(() => {
      for (const [m, left] of markers) m.style.left = `${left}%`;
    }));
  }
}

// ---------- tiles ----------
function tile(label, value, unit, detail, cls = '', counter = null) {
  const v = el('div', { class: `v ${cls}` });
  if (counter) {
    const span = el('span');
    countUp(span, counter.value, counter.format);
    v.append(span);
  } else v.append(value);
  if (unit) v.append(' ', el('small', {}, unit));
  return el('div', { class: 'tile' }, el('div', { class: 'k' }, label), v,
    el('div', { class: 'd' }, ...[].concat(detail)));
}

function renderTiles(row, isToday) {
  const box = $('tiles');
  box.replaceChildren();
  const now = summary.now;
  const p = isToday && now ? now.position : null;
  let delay = 0;
  const add = (node) => { node.style.setProperty('--d', `${delay * 0.07}s`); delay += 1; box.append(node); };
  if (isToday && now) {
    if (p) {
      const stop = stopInfo(now);
      const entry = p.entry ?? p.entry_price;
      add(tile(t('tile.pos'), p.long ? 'LONG' : 'SHORT',
        `${num(p.margin)} USDC · ${p.leverage ?? now.leverage ?? '—'}x` + (p.size ? ` · ${num(p.size, 5)} BTC` : ''),
        t('tile.pos.d', { entry: num(entry), now: num(now.price) })
          + (stop.price ? t('tile.pos.stop', { stop: num(stop.price) }) : '')
          + (stop.phase ? t('tile.pos.stopphase', { phase: tmap('stopPhases', stop.phase) }) : '')
          + (stop.best ? t('tile.pos.best', { v: num(stop.best) }) : ''),
        p.long ? 'long-t' : 'short-t'));
      const shown = now.estimate ?? now.unrealized;
      const detail = [t('tile.unreal.price', { v: num(now.unrealized, 2, true), pct: num(100 * now.unrealized / p.margin, 1, true) }),
        el('br'), t('tile.unreal.fees')];
      add(tile(t('tile.unreal'), '', 'USDC', detail, tone(shown),
        { value: shown, format: (v) => num(v, 2, true) }));
    } else {
      add(tile(t('tile.pos'), t('tile.pos.none'), '',
        now.paused ? [el('span', { class: 'chip paused' }, t('now.paused')), ' ', t('tile.pos.none.d')] : t('tile.pos.none.d')));
    }
  }
  const closes = t('tile.closes', { n: row.closes }) + (row.unverified ? t('tile.unverified', { n: row.unverified }) : '');
  const open = p ? (now.estimate ?? now.unrealized) : null;
  const costDetail = [t('tile.cost.d')];
  if (row.opens) costDetail.push(el('br'), t('tile.cost.opens', { n: row.opens }));
  add(tile(t('tile.day'), '', 'USDC', closes, tone(row.pnl),
    { value: row.pnl, format: (v) => num(v, 2, true) }));
  add(tile(t('tile.cum'), '', 'USDC',
    open === null ? t('tile.cum.d')
      : [t('tile.cum.d'), el('br'), t('tile.cum.open'),
        el('span', { class: tone(row.cumulative + open) }, `${num(row.cumulative + open, 2, true)} USDC`)],
    tone(row.cumulative), { value: row.cumulative, format: (v) => num(v, 2, true) }));
  add(tile(t('tile.cost'), '', 'USDC', costDetail, '',
    { value: row.fees ?? 0, format: (v) => num(v) }));
  add(tile(t('tile.signals'), '', '',
    row.has_signals ? t('tile.signals.end', { side: SIDE[row.end_side] || '—' }) : t('tile.signals.none'),
    '', { value: row.flips, format: (v) => String(Math.round(v)) }));
}

function renderNow(isToday) {
  const card = $('now');
  const now = summary.now;
  card.hidden = !(isToday && now);
  if (card.hidden) return;
  const stop = stopInfo(now);
  const parts = [el('span', { class: 'now-item phase' }, tmap('phases', now.phase))];
  if (now.paused) parts.push(el('span', { class: 'chip paused' }, t('now.paused')));
  const item = (text) => el('span', { class: 'now-item' }, text);
  parts.push(item(t('now.usdc', { v: num(now.usdc ?? now.usdt) })),
    item(t('now.ema', { side: sideLabel(now.trend) })),
    item(t('now.ut', { side: sideLabel(now.ut_side) })),
    item(t('now.desired', { side: sideLabel(now.desired) })),
    item(now.margin_pct
      ? t('now.dyn', { pct: num(now.margin_pct, 0), min: num(now.margin), lev: now.leverage })
        + (now.next_margin ? t('now.next', { v: num(now.next_margin) }) : '')
      : t('now.fixed', { v: num(now.margin), lev: now.leverage })
        + (now.next_margin ? t('now.next', { v: num(now.next_margin) }) : '')));
  if (stop.price) {
    parts.push(item(t('now.stop', { v: num(stop.price) })
      + (stop.phase ? ` (${t('now.stopphase', { phase: tmap('stopPhases', stop.phase) })})` : '')
      + (stop.best ? ` · ${t('now.best', { v: num(stop.best) })}` : '')));
  }
  if (now.entry_block) parts.push(el('span', { class: 'now-item neg' }, t('now.entryblock', { v: entryBlockText(now.entry_block) })));
  if (now.error) parts.push(el('span', { class: 'now-item neg' }, t('now.error', { v: now.error })));
  if (now.updated) parts.push(item(t('now.updated', { t: hm(new Date(now.updated)) })));
  $('now-body').replaceChildren(...parts);
}

// ---------- price chart ----------
function gradient(id, stops) {
  const g = svg('linearGradient', { id, x1: 0, y1: 0, x2: 0, y2: 1 });
  for (const [offset, color] of stops) g.append(svg('stop', { offset, 'stop-color': color }));
  return g;
}
function renderPrice(day, data) {
  const wrap = $('price');
  wrap.replaceChildren();
  const candles = data.candles || [];
  if (candles.length < 2) {
    wrap.append(el('p', { class: 'empty' }, t('chart.empty')));
    return;
  }
  const [start, end] = dayRange(day);
  const W = 920, H = 300, L = 58, R = 14, T = 14, B = 30;
  const marks = (data.events || []).filter((e) => (e.kind === 'open' || e.kind === 'close') && e.price);
  const prices = candles.flatMap((c) => [c.close]).concat(marks.map((e) => e.price));
  let lo = Math.min(...prices), hi = Math.max(...prices);
  const pad = Math.max((hi - lo) * 0.08, 5);
  lo -= pad; hi += pad;
  const x = (ms) => L + ((ms - start) / (end - start)) * (W - L - R);
  const y = (p) => T + ((hi - p) / (hi - lo)) * (H - T - B);
  const step = (W - L - R) / 96;
  const root = svg('svg', { class: 'chart', viewBox: `0 0 ${W} ${H}`, role: 'img',
    'aria-label': t('chart.aria') });
  const defs = svg('defs');
  defs.append(gradient('price-grad', [[0, 'rgba(247,147,26,.30)'], [1, 'rgba(247,147,26,0)']]));
  root.append(defs);
  // EMA side bands: merge consecutive candles with the same side
  let run = null;
  const flush = () => {
    if (run && run.side) root.append(svg('rect', { class: `band ${run.side === 1 ? 'long' : 'short'}`,
      x: (x(run.from) - step).toFixed(1), y: T, width: (x(run.to) - x(run.from) + step).toFixed(1), height: H - T - B }));
  };
  for (const c of candles) {
    if (run && run.side === c.side) run.to = c.t; else { flush(); run = { side: c.side, from: c.t, to: c.t }; }
  }
  flush();
  // grid
  const span = hi - lo;
  const tick = [1, 2, 2.5, 5, 10, 20, 25, 50, 100, 200, 250, 500, 1000, 2000].find((v) => span / v <= 6) || 2000;
  for (let v = Math.ceil(lo / tick) * tick; v < hi; v += tick) {
    root.append(svg('line', { class: 'grid', x1: L, x2: W - R, y1: y(v).toFixed(1), y2: y(v).toFixed(1) }));
    const label = svg('text', { class: 'axis', x: L - 8, y: (y(v) + 4).toFixed(1), 'text-anchor': 'end' });
    label.textContent = num(v, tick < 1 ? 1 : 0);
    root.append(label);
  }
  for (let h = 0; h <= 24; h += 3) {
    const label = svg('text', { class: 'axis', x: x(start + h * 3600000).toFixed(1), y: H - 10, 'text-anchor': 'middle' });
    label.textContent = `${String(h).padStart(2, '0')}h`;
    root.append(label);
  }
  const line = candles.map((c, i) => `${i ? 'L' : 'M'}${x(c.t).toFixed(1)},${y(c.close).toFixed(1)}`).join(' ');
  root.append(svg('path', { class: 'price-area',
    d: `${line} L${x(candles.at(-1).t).toFixed(1)},${H - B} L${x(candles[0].t).toFixed(1)},${H - B} Z` }));
  const pricePath = svg('path', { class: 'price', d: line });
  root.append(pricePath);
  if (!REDUCED && pricePath.getTotalLength) {
    const len = pricePath.getTotalLength();
    pricePath.style.strokeDasharray = len;
    pricePath.style.strokeDashoffset = len;
    pricePath.getBoundingClientRect();
    pricePath.style.transition = 'stroke-dashoffset 1.1s cubic-bezier(.22,.8,.3,1)';
    pricePath.style.strokeDashoffset = '0';
  }
  // trade markers
  for (const e of marks) {
    const at = Date.parse(e.t), px = x(at), py = y(e.price);
    let node, text;
    if (e.kind === 'open') {
      const pts = e.long ? [[px, py - 8], [px - 7, py + 5], [px + 7, py + 5]] : [[px, py + 8], [px - 7, py - 5], [px + 7, py - 5]];
      node = svg('polygon', { class: `mark ${e.long ? 'long' : 'short'}`, points: pts.map((p) => p.map((n) => n.toFixed(1)).join(',')).join(' ') });
      text = t('chart.opened', { t: hm(new Date(at)), side: e.long ? 'LONG' : 'SHORT', p: num(e.price) });
    } else {
      node = svg('circle', { class: `mark close ${tone(e.pnl)}`, cx: px.toFixed(1), cy: py.toFixed(1), r: 6 });
      text = t('chart.closed', { t: hm(new Date(at)), p: num(e.price), reason: tmap('reasons', e.reason) }) + (e.verified ? ` · ${num(e.pnl, 2, true)} USDC` : '');
    }
    node.addEventListener('mousemove', (ev) => { ev.stopPropagation(); showTip(text, ev); });
    node.addEventListener('mouseleave', hideTip);
    root.append(node);
  }
  // crosshair + tooltip
  const cross = svg('line', { class: 'cross', y1: T, y2: H - B, visibility: 'hidden' });
  const cursor = svg('circle', { class: 'cursor', r: 4, visibility: 'hidden' });
  root.insertBefore(cross, root.querySelector('.mark'));
  root.insertBefore(cursor, root.querySelector('.mark'));
  root.addEventListener('mousemove', (ev) => {
    const box = root.getBoundingClientRect();
    const mx = ((ev.clientX - box.left) / box.width) * W;
    const at = start + ((mx - L) / (W - L - R)) * (end - start);
    let best = candles[0];
    for (const c of candles) if (Math.abs(c.t - at) < Math.abs(best.t - at)) best = c;
    cross.setAttribute('x1', x(best.t)); cross.setAttribute('x2', x(best.t));
    cursor.setAttribute('cx', x(best.t)); cursor.setAttribute('cy', y(best.close));
    cross.setAttribute('visibility', 'visible'); cursor.setAttribute('visibility', 'visible');
    showTip(t('chart.hover', { t: hm(new Date(best.t)), p: num(best.close), side: SIDE[best.side] || '—' })
      + (best.action ? t('chart.signal', { a: tmap('actions', best.action) }) : ''), ev);
  });
  root.addEventListener('mouseleave', () => {
    cross.setAttribute('visibility', 'hidden'); cursor.setAttribute('visibility', 'hidden'); hideTip();
  });
  wrap.append(root);
}

// ---------- timeline ----------
function renderTimeline(data) {
  const box = $('timeline');
  box.replaceChildren();
  const rows = [];
  for (const c of data.candles || []) {
    if (!c.action) continue;
    const cls = c.action.includes('AL') ? 'long' : c.action.includes('AS') ? 'short' : '';
    rows.push([c.t, 'signal', '◆', [el('span', { class: `chip ${cls}` }, t('tl.signal'))],
      t('tl.signal.d', { a: tmap('actions', c.action), p: num(c.close) })
        + (c.allow === false ? t('tl.deferred') : ''), null]);
  }
  for (const e of data.events || []) {
    const at = Date.parse(e.t);
    if (e.kind === 'open') {
      rows.push([at, e.long ? 'long' : 'short', e.long ? '▲' : '▼',
        [el('span', { class: `chip ${e.long ? 'long' : 'short'}` }, e.long ? 'LONG' : 'SHORT'),
          el('span', { class: 'chip' }, t('tl.open'))],
        t('tl.open.d', { size: num(e.size, 5), m: num(e.margin), lev: e.leverage ?? (summary.now && summary.now.leverage) ?? '—', p: num(e.price) }),
        null]);
    } else if (e.kind === 'close') {
      let text = tmap('reasons', e.reason) || t('tl.close');
      if (e.price) text += t('tl.exit', { p: num(e.price) });
      text += e.verified ? t('tl.pnl', { v: num(e.pnl, 2, true) }) : t('tl.unverified');
      rows.push([at, e.verified ? tone(e.pnl) : '', '●',
        [el('span', { class: 'chip' }, t('tl.close'))], text,
        e.verified ? el('span', { class: `tl-pnl ${tone(e.pnl)}` }, `${num(e.pnl, 2, true)} USDC`) : null]);
    }
  }
  if (!rows.length) {
    box.append(el('p', { class: 'empty' }, t('tl.empty')));
    return;
  }
  rows.sort((a, b) => b[0] - a[0]);
  const list = el('div', { class: 'tl', role: 'list' });
  rows.forEach(([at, cls, icon, kind, detail, result], i) => {
    list.append(el('div', { class: 'tl-item', role: 'listitem', style: `--d:${Math.min(i, 14) * 0.045}s` },
      el('span', { class: `tl-dot ${cls}`, 'aria-hidden': 'true' }, icon),
      el('span', { class: 'tl-time' }, hm(new Date(at))),
      ...kind,
      el('span', { class: 'tl-detail' }, detail),
      result));
  });
  box.append(list);
}

// ---------- equity curve + P&L bars + history ----------
function renderEquity(day) {
  const wrap = $('equity');
  wrap.replaceChildren();
  const days = summary.days;
  if (!days.length) return;
  const W = 920, H = 190, L = 58, R = 16, T = 16, B = 30;
  const values = days.map((d) => d.cumulative);
  let lo = Math.min(0, ...values), hi = Math.max(0, ...values);
  const pad = Math.max((hi - lo) * 0.12, 1);
  lo -= pad; hi += pad;
  const x = (i) => L + (days.length === 1 ? (W - L - R) / 2 : (i / (days.length - 1)) * (W - L - R));
  const y = (v) => T + ((hi - v) / (hi - lo)) * (H - T - B);
  const root = svg('svg', { class: 'chart', viewBox: `0 0 ${W} ${H}`, role: 'img', 'aria-label': t('card.equity') });
  const defs = svg('defs');
  defs.append(gradient('equity-grad', [[0, 'rgba(247,147,26,.38)'], [1, 'rgba(247,147,26,0)']]));
  root.append(defs);
  root.append(svg('line', { class: 'zero', x1: L, x2: W - R, y1: y(0), y2: y(0) }));
  for (const v of [hi - pad, 0, lo + pad]) {
    const lab = svg('text', { class: 'axis', x: L - 8, y: y(v) + 4, 'text-anchor': 'end' });
    lab.textContent = num(v, Math.abs(v) < 10 ? 1 : 0, v !== 0);
    root.append(lab);
  }
  const line = days.map((d, i) => `${i ? 'L' : 'M'}${x(i).toFixed(1)},${y(d.cumulative).toFixed(1)}`).join(' ');
  root.append(svg('path', { class: 'equity-area',
    d: `${line} L${x(days.length - 1).toFixed(1)},${y(0).toFixed(1)} L${x(0).toFixed(1)},${y(0).toFixed(1)} Z` }));
  const path = svg('path', { class: 'equity-line', d: line });
  root.append(path);
  if (!REDUCED && path.getTotalLength) {
    const len = path.getTotalLength();
    path.style.strokeDasharray = len;
    path.style.strokeDashoffset = len;
    path.getBoundingClientRect();
    path.style.transition = 'stroke-dashoffset 1.2s cubic-bezier(.22,.8,.3,1)';
    path.style.strokeDashoffset = '0';
  }
  const sel = days.findIndex((d) => d.day === day);
  if (sel >= 0) {
    root.append(svg('circle', { class: 'cursor', cx: x(sel).toFixed(1), cy: y(days[sel].cumulative).toFixed(1), r: 5 }));
  }
  const every = Math.max(1, Math.ceil(days.length / 8));
  days.forEach((d, i) => {
    if (i % every && i !== days.length - 1) return;
    const lab = svg('text', { class: `axis${d.day === day ? ' sel' : ''}`, x: x(i).toFixed(1), y: H - 10, 'text-anchor': 'middle' });
    lab.textContent = short(d.day);
    root.append(lab);
  });
  const hit = svg('rect', { class: 'hitbar', x: L, y: T, width: W - L - R, height: H - T - B });
  hit.addEventListener('mousemove', (ev) => {
    const box = root.getBoundingClientRect();
    const mx = ((ev.clientX - box.left) / box.width) * W;
    const i = Math.max(0, Math.min(days.length - 1,
      Math.round(((mx - L) / (W - L - R)) * (days.length - 1))));
    showTip(`${full(days[i].day)} · ${num(days[i].cumulative, 2, true)} USDC`, ev);
  });
  hit.addEventListener('mouseleave', hideTip);
  hit.addEventListener('click', (ev) => {
    const box = root.getBoundingClientRect();
    const mx = ((ev.clientX - box.left) / box.width) * W;
    const i = Math.max(0, Math.min(days.length - 1,
      Math.round(((mx - L) / (W - L - R)) * (days.length - 1))));
    location.hash = days[i].day;
  });
  root.append(hit);
  wrap.append(root);
}

function renderBars(day) {
  const wrap = $('bars');
  wrap.replaceChildren();
  const days = summary.days.slice(-21);
  const W = 920, H = 170, L = 58, R = 14, T = 16, B = 30;
  const top = Math.max(1, ...days.map((d) => Math.abs(d.pnl)));
  const mid = T + (H - T - B) / 2, scale = (H - T - B) / 2 / top;
  const slot = (W - L - R) / days.length, bw = Math.min(28, slot - 6);
  const root = svg('svg', { class: 'chart', viewBox: `0 0 ${W} ${H}`, role: 'img', 'aria-label': t('bars.aria') });
  const defs = svg('defs');
  defs.append(gradient('bar-pos', [[0, '#2ee06f'], [1, 'rgba(46,224,111,.35)']]),
    gradient('bar-neg', [[0, 'rgba(255,107,108,.35)'], [1, '#ff6b6c']]));
  root.append(defs);
  root.append(svg('line', { class: 'zero', x1: L, x2: W - R, y1: mid, y2: mid }));
  for (const [label, yy] of [['0', mid + 4], [`+${num(top, 1)}`, T + 8], [`−${num(top, 1)}`, H - B]]) {
    const lab = svg('text', { class: 'axis', x: L - 8, y: yy, 'text-anchor': 'end' });
    lab.textContent = label;
    root.append(lab);
  }
  days.forEach((d, i) => {
    const cx = L + slot * i + slot / 2;
    const h = d.pnl === 0 ? 0 : Math.max(Math.abs(d.pnl) * scale, 2);
    const sel = d.day === day ? ' sel' : '';
    const bar = svg('rect', { class: `bar ${tone(d.pnl)}${sel}`, x: (cx - bw / 2).toFixed(1),
      y: (d.pnl > 0 ? mid - h : mid).toFixed(1), width: bw.toFixed(1), height: h.toFixed(1), rx: 3 });
    if (!REDUCED) {
      bar.style.transformOrigin = `${cx}px ${mid}px`;
      bar.style.transform = 'scaleY(0)';
      bar.style.transition = `transform .7s cubic-bezier(.22,.8,.3,1) ${i * 0.03}s`;
      requestAnimationFrame(() => requestAnimationFrame(() => { bar.style.transform = 'scaleY(1)'; }));
    }
    root.append(bar);
    if (days.length <= 14 || i % 2 === 0 || sel) {
      const lab = svg('text', { class: `axis${sel}`, x: cx.toFixed(1), y: H - 10, 'text-anchor': 'middle' });
      lab.textContent = short(d.day);
      root.append(lab);
    }
    const hit = svg('rect', { class: 'hitbar', x: (cx - slot / 2 + 1).toFixed(1), y: T, width: (slot - 2).toFixed(1), height: H - T - B });
    const text = t('bars.tip', { d: short(d.day), v: num(d.pnl, 2, true), c: d.closes, o: d.opens ?? 0 });
    hit.addEventListener('mousemove', (ev) => showTip(text, ev));
    hit.addEventListener('mouseleave', hideTip);
    hit.addEventListener('click', () => { location.hash = d.day; });
    root.append(hit);
  });
  wrap.append(root);
}

function renderWeeks(day) {
  const body = $('weeks');
  body.replaceChildren();
  const [y, m, d] = day.split('-').map(Number);
  const sel = new Date(Date.UTC(y, m - 1, d));
  sel.setUTCDate(sel.getUTCDate() - ((sel.getUTCDay() + 6) % 7));
  const selStart = sel.toISOString().slice(0, 10);
  for (const w of [...(summary.weeks || [])].reverse()) {
    const [ys, ms, ds] = w.start.split('-').map(Number);
    const end = new Date(Date.UTC(ys, ms - 1, ds + 6)).toISOString().slice(0, 10);
    const label = t('week.range', { a: short(w.start), b: short(end) }) + (w.start === summary.weeks.at(-1).start ? t('week.live') : '');
    const after = w.after_fees ?? w.pnl;
    body.append(el('tr', { class: w.start === selStart ? 'sel' : '' },
      el('td', {}, el('a', { href: `#${w.start < summary.days[0].day ? summary.days[0].day : w.start}` }, label)),
      el('td', { class: `n ${tone(w.pnl)}` }, num(w.pnl, 2, true)),
      el('td', { class: 'n' }, num(w.fees ?? 0)),
      el('td', { class: 'n' }, String(w.opens ?? 0)),
      el('td', { class: 'n' }, String(w.closes ?? 0)),
      el('td', { class: `n ${tone(after)}` }, el('b', {}, num(after, 2, true)))));
  }
}

function renderHistory(day) {
  const body = $('history');
  body.replaceChildren();
  for (const d of [...summary.days].reverse()) {
    body.append(el('tr', { class: d.day === day ? 'sel' : '' },
      el('td', {}, el('a', { href: `#${d.day}` }, full(d.day))),
      el('td', { class: `n ${tone(d.pnl)}` }, num(d.pnl, 2, true)),
      el('td', { class: `n ${tone(d.cumulative)}` }, num(d.cumulative, 2, true)),
      el('td', { class: 'n' }, String(d.closes + d.unverified)),
      el('td', { class: 'n' }, String(d.opens ?? 0)),
      el('td', { class: 'n' }, String(d.flips)),
      el('td', {}, d.has_signals ? (SIDE[d.end_side] || '—') : '—')));
  }
}

// ---------- page ----------
async function show() {
  const days = summary.days.map((d) => d.day);
  let day = decodeURIComponent(location.hash.slice(1));
  if (!days.includes(day)) day = summary.today;
  const i = days.indexOf(day);
  const isToday = day === summary.today;
  renderManual();
  renderStatus();
  $('title').textContent = dayTitle(day);
  document.title = `perpbtclighter · ${full(day)}`;
  $('generated').textContent = t('generated', { when: new Date(summary.generated).toLocaleString(loc(), { timeZone: TZ }) })
    + (isToday ? t('generated.live') : '');
  for (const [id, target] of [['prev', days[i - 1]], ['next', days[i + 1]], ['today', summary.today]]) {
    $(id).href = target ? `#${target}` : '#';
    $(id).classList.toggle('off', !target || (id === 'today' && isToday));
  }
  const notes = (summary.notes || []).map((n) => t(`note.${n.code}`, { d: n.detail }));
  if (!summary.notes && summary.note) notes.push(summary.note);
  $('note').hidden = !notes.length;
  $('note').textContent = notes.length ? `⚠ ${notes.join('; ')}` : '';
  const main = $('main');
  main.classList.remove('day-fade');
  void main.offsetWidth;
  main.classList.add('day-fade');
  renderPosition(isToday);
  renderTiles(summary.days[i], isToday);
  renderNow(isToday);
  renderEquity(day);
  renderBars(day);
  renderWeeks(day);
  renderHistory(day);
  let data = { candles: [], events: [] };
  try { data = await getJSON(`day/${day}.json`); } catch (error) { $('note').hidden = false; $('note').textContent = `⚠ ${error.message}`; }
  renderPrice(day, data);
  renderTimeline(data);
}

async function load() {
  try {
    summary = await getJSON('summary.json');
  } catch (error) {
    $('title').textContent = t('load.fail');
    $('generated').textContent = error.message;
    $('tiles').replaceChildren(el('div', { class: 'tile' },
      el('div', { class: 'k' }, t('load.fail')), el('div', { class: 'd' }, error.message)));
    return;
  }
  await show();
}

// Gentle auto-refresh: re-fetch the summary every 60 s and re-render only when the
// server produced a newer one, preserving scroll position. Skipped while a manual
// refresh/command is in flight or the tab is hidden.
async function autoRefresh() {
  if (document.visibilityState !== 'visible' || refreshing || !summary) return;
  try {
    const fresh = await getJSON('summary.json');
    if (fresh.generated === summary.generated) return;
    summary = fresh;
    const y = window.scrollY;
    await show();
    window.scrollTo(0, y);
  } catch (error) { /* keep showing the last good data */ }
}

// Static texts (data-i18n) and the language switch.
function applyStatic() {
  document.documentElement.lang = LOCALES[LANG];
  for (const node of document.querySelectorAll('[data-i18n]')) node.textContent = t(node.dataset.i18n);
  for (const btn of document.querySelectorAll('.lang button')) btn.setAttribute('aria-pressed', String(btn.dataset.lang === LANG));
}
for (const btn of document.querySelectorAll('.lang button')) {
  btn.addEventListener('click', () => { setLang(btn.dataset.lang); applyStatic(); if (summary) show(); });
}
// "Refresh now": ask the server to run the data job, then wait for a newer summary.json.
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
async function refreshNow() {
  const button = $('refresh'), msg = $('refresh-msg');
  const before = summary && summary.generated;
  refreshing = true;
  button.disabled = true;
  button.classList.add('busy');
  msg.textContent = t('refresh.running');
  try {
    const response = await fetch('refresh', { method: 'POST', cache: 'no-store' });
    if (response.status === 429) {
      const wait = Number(response.headers.get('Retry-After')) || 60;
      msg.textContent = t('refresh.busy', { s: wait });
      return;
    }
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    for (let i = 0; i < 60; i += 1) {          // up to ~2 min (a first run backfills signals)
      await sleep(2000);
      const fresh = await getJSON('summary.json');
      if (fresh.generated !== before) {
        summary = fresh;
        await show();
        msg.textContent = t('refresh.done', { t: hm(new Date()) });
        return;
      }
    }
    msg.textContent = t('refresh.slow');
  } catch (error) {
    msg.textContent = t('refresh.fail', { d: error.message });
  } finally {
    refreshing = false;
    button.disabled = false;
    button.classList.remove('busy');
  }
}
$('refresh').addEventListener('click', refreshNow);

// Manual open/close/pause/resume/stop: the server checks the control password; the bot checks too.
function renderManual() {
  const box = $('manual'), now = summary && summary.now;
  box.hidden = !now;
  if (!now) return;
  const pos = now.position, side = now.trend > 0 ? 'LONG' : now.trend < 0 ? 'SHORT' : null;
  const open = $('manual-open');
  open.textContent = side ? t('manual.open', { side }) : t('manual.open.none');
  open.className = `manual-btn ${side === 'SHORT' ? 'short' : ''}`;
  open.disabled = Boolean(pos) || !side;  // manual open overrides pause/stop
  $('manual-close').disabled = !pos;
  $('manual-pause').disabled = Boolean(now.paused);
  $('manual-resume').disabled = !now.paused;
  $('manual-stop').disabled = Boolean(now.paused) && !pos;
}
function manualMsg(text) {
  const msg = $('manual-msg');
  msg.textContent = text;
  msg.classList.remove('flash');
  void msg.offsetWidth;
  msg.classList.add('flash');
}
async function manual(action) {
  const now = summary && summary.now, key = $('manual-key').value.trim();
  if (!key) { manualMsg(t('manual.nokey')); return; }
  const side = action === 'open' ? (now.trend > 0 ? 'LONG' : 'SHORT')
    : action === 'close' && now.position ? (now.position.long ? 'LONG' : 'SHORT') : '';
  const question = action === 'open'
    ? t('manual.confirm.open', { side, m: num(now.next_margin || now.margin), l: now.leverage })
    : t(`manual.confirm.${action}`, { side });
  if (!window.confirm(question)) return;
  for (const id of ['manual-open', 'manual-close', 'manual-pause', 'manual-resume', 'manual-stop']) $(id).disabled = true;
  refreshing = true;
  try {
    const response = await fetch('control', {
      method: 'POST', cache: 'no-store',
      headers: { 'Content-Type': 'application/json', 'X-Control-Key': key },
      body: JSON.stringify({ action }),
    });
    const wait = Number(response.headers.get('Retry-After')) || 0;
    if (response.status === 401) { manualMsg(t('manual.wrong')); return; }
    if (response.status === 423) { manualMsg(t('manual.locked', { m: Math.ceil(wait / 60) || 15 })); return; }
    if (response.status === 429) { manualMsg(t('manual.busy', { s: wait || 15 })); return; }
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    manualMsg(t('manual.sent'));
    await sleep(10000);                        // the bot loops every few seconds; no chain settlement on Lighter
    refreshing = false;
    await refreshNow();
    manualMsg('');
  } catch (error) {
    manualMsg(t('manual.fail', { d: error.message }));
  } finally {
    refreshing = false;
    renderManual();
  }
}
$('manual-open').addEventListener('click', () => manual('open'));
$('manual-close').addEventListener('click', () => manual('close'));
$('manual-pause').addEventListener('click', () => manual('pause'));
$('manual-resume').addEventListener('click', () => manual('resume'));
$('manual-stop').addEventListener('click', () => manual('stop'));

// Scroll reveal for cards below the fold.
if (!REDUCED && 'IntersectionObserver' in window) {
  const io = new IntersectionObserver((entries) => {
    for (const entry of entries) {
      if (entry.isIntersecting) { entry.target.classList.add('in'); io.unobserve(entry.target); }
    }
  }, { threshold: 0.08 });
  for (const node of document.querySelectorAll('.reveal')) io.observe(node);
} else {
  for (const node of document.querySelectorAll('.reveal')) node.classList.add('in');
}
applyStatic();
heroCanvas();
window.addEventListener('hashchange', () => { if (summary) show(); });
load();
setInterval(autoRefresh, 60 * 1000);
