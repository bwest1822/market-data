// TradeOS strategy engine: rule evaluation + daily-bar backtest + the approval funnel. Shared by the app (backtests) and the
// tradeos-watch edge function (live signals), so both read rules the same way. Sets globalThis.TOSStrat.
(function (root) {
  // ---- indicators over bars [{o,h,l,c}] ----
  const smaS = (a, n) => { const o = new Array(a.length).fill(null); let s = 0; for (let i = 0; i < a.length; i++) { s += a[i]; if (i >= n) s -= a[i - n]; if (i >= n - 1) o[i] = s / n; } return o; };
  const emaS = (a, n) => { const k = 2 / (n + 1), o = new Array(a.length).fill(null); let e = null; for (let i = 0; i < a.length; i++) { e = e == null ? a[i] : a[i] * k + e * (1 - k); if (i >= n - 1) o[i] = e; } return o; };
  function rsiS(c, n) { const o = new Array(c.length).fill(null); if (c.length <= n + 1) return o; let g = 0, l = 0;
    for (let i = 1; i <= n; i++) { const d = c[i] - c[i - 1]; if (d > 0) g += d; else l -= d; } g /= n; l /= n; o[n] = l ? 100 - 100 / (1 + g / l) : 100;
    for (let i = n + 1; i < c.length; i++) { const d = c[i] - c[i - 1]; g = (g * (n - 1) + Math.max(d, 0)) / n; l = (l * (n - 1) + Math.max(-d, 0)) / n; o[i] = l ? 100 - 100 / (1 + g / l) : 100; } return o; }
  function adxS(b, n) { const L = b.length, o = new Array(L).fill(null); if (L < 2 * n + 2) return o; let tr = 0, pd = 0, md = 0, adx = null; const dx = [];
    for (let i = 1; i < L; i++) { const up = b[i].h - b[i - 1].h, dn = b[i - 1].l - b[i].l, t = Math.max(b[i].h - b[i].l, Math.abs(b[i].h - b[i - 1].c), Math.abs(b[i].l - b[i - 1].c));
      const p = up > dn && up > 0 ? up : 0, m = dn > up && dn > 0 ? dn : 0;
      if (i <= n) { tr += t; pd += p; md += m; if (i < n) continue; } else { tr = tr - tr / n + t; pd = pd - pd / n + p; md = md - md / n + m; }
      const pdi = tr ? 100 * pd / tr : 0, mdi = tr ? 100 * md / tr : 0, d = pdi + mdi ? 100 * Math.abs(pdi - mdi) / (pdi + mdi) : 0; dx.push(d);
      if (dx.length === n) adx = dx.reduce((s, x) => s + x, 0) / n; else if (dx.length > n) adx = (adx * (n - 1) + d) / n;
      if (dx.length >= n) o[i] = adx; } return o; }
  const hhvS = (b, n) => b.map((_, i) => i < n ? null : Math.max(...b.slice(i - n, i).map(x => x.h)));
  const llvS = (b, n) => b.map((_, i) => i < n ? null : Math.min(...b.slice(i - n, i).map(x => x.l)));

  const DEFAULT_COST = 0.1; // % round trip: spread + slippage on liquid US stocks (no commission)
  const IND = { close: 'Close', sma: 'SMA', ema: 'EMA', rsi: 'RSI', adx: 'ADX', hhv: 'Highest high', llv: 'Lowest low', num: 'Number' };
  const OPS = { '>': 'is above', '<': 'is below', xa: 'crosses above', xb: 'crosses below' };
  function series(bars) {
    const cache = {}, c = bars.map(b => b.c);
    return (x) => {
      if (x.k === 'num') return null;
      const key = x.k + ':' + (x.n || ''); if (cache[key]) return cache[key];
      const n = Math.max(1, Math.min(400, +x.n || 14));
      return cache[key] = x.k === 'close' ? c : x.k === 'sma' ? smaS(c, n) : x.k === 'ema' ? emaS(c, n) : x.k === 'rsi' ? rsiS(c, n) : x.k === 'adx' ? adxS(bars, n) : x.k === 'hhv' ? hhvS(bars, n) : x.k === 'llv' ? llvS(bars, n) : c;
    };
  }
  const val = (S, x, i) => x.k === 'num' ? +x.n : (S(x)[i]);
  function cond(S, cd, i) {
    const a = val(S, cd.a, i), b = val(S, cd.b, i); if (a == null || b == null || isNaN(a) || isNaN(b)) return false;
    if (cd.op === '>') return a > b; if (cd.op === '<') return a < b;
    if (i < 1) return false; const a0 = val(S, cd.a, i - 1), b0 = val(S, cd.b, i - 1); if (a0 == null || b0 == null) return false;
    return cd.op === 'xa' ? a > b && a0 <= b0 : a < b && a0 >= b0;
  }
  // groups: [[cond, cond], [cond]] = (c1 AND c2) OR (c3)
  const anyGroup = (S, groups, i) => (groups || []).some(g => g.length && g.every(cd => cond(S, cd, i)));
  const descX = x => x.k === 'num' ? String(x.n) : x.k === 'close' ? 'Close' : `${IND[x.k]}(${x.n})`;
  const describe = groups => (groups || []).filter(g => g.length).map(g => g.map(cd => `${descX(cd.a)} ${OPS[cd.op]} ${descX(cd.b)}`).join(' and ')).join(' OR ') || 'no rule';

  // Signals on the last bar (for the live bot). bars include today's provisional bar.
  function signalsNow(bars, R) {
    const S = series(bars), i = bars.length - 1, out = [];
    if (i < 2) return out;
    const sides = R.side === 'long' ? ['long'] : R.side === 'short' ? ['short'] : ['long', 'short'];
    for (const sd of sides) { const r = R[sd] || {};
      if (anyGroup(S, r.entry, i) && !anyGroup(S, r.entry, i - 1)) out.push({ side: sd, type: 'entry' });
      if (anyGroup(S, r.exit, i) && !anyGroup(S, r.exit, i - 1)) out.push({ side: sd, type: 'exit' }); }
    return out;
  }

  // Backtest: signal on a bar's close, fill at the next open; stop/target checked intrabar (stop first if both hit).
  function backtest(bars, R, opt = {}) {
    const S = series(bars), n = bars.length, trades = []; let pos = null;
    const stopP = Math.max(0.05, +R.stop || 0) / 100, tgtP = Math.max(0, +R.target || 0) / 100;
    const sides = R.side === 'long' ? ['long'] : R.side === 'short' ? ['short'] : ['long', 'short'];
    const warm = Math.min(n - 2, opt.warmup || 50), costRT = Math.max(0, opt.cost == null ? DEFAULT_COST : +opt.cost) / 100; // round-trip cost, % of price
    const close = (i, px, why) => { const ret = (pos.side === 'long' ? px / pos.px - 1 : pos.px / px - 1) - costRT;
      trades.push({ side: pos.side, in: bars[pos.i].d || bars[pos.i].t, out: bars[i].d || bars[i].t, inPx: pos.px, outPx: px, ret, R: ret / stopP, bars: i - pos.i, why }); pos = null; };
    for (let i = warm; i < n; i++) {
      const b = bars[i];
      if (pos && i > pos.i) { // intrabar exits
        if (pos.side === 'long') { if (b.l <= pos.stop) { close(i, Math.min(b.o, pos.stop), 'stop'); } else if (pos.tgt && b.h >= pos.tgt) { close(i, Math.max(b.o, pos.tgt), 'target'); } }
        else { if (b.h >= pos.stop) { close(i, Math.max(b.o, pos.stop), 'stop'); } else if (pos.tgt && b.l <= pos.tgt) { close(i, Math.min(b.o, pos.tgt), 'target'); } }
      }
      if (i >= n - 1) break;
      const nx = bars[i + 1];
      if (pos) { const r = R[pos.side] || {}, opp = pos.side === 'long' ? 'short' : 'long';
        const ex = anyGroup(S, r.exit, i) || (R.opp && sides.includes(opp) && anyGroup(S, (R[opp] || {}).entry, i));
        if (ex) { close(i + 1, nx.o, 'rule'); } }
      if (!pos) for (const sd of sides) { if (anyGroup(S, (R[sd] || {}).entry, i)) { const px = nx.o;
          pos = { side: sd, i: i + 1, px, stop: sd === 'long' ? px * (1 - stopP) : px * (1 + stopP), tgt: tgtP ? (sd === 'long' ? px * (1 + tgtP) : px * (1 - tgtP)) : null }; break; } }
    }
    if (pos) close(n - 1, bars[n - 1].c, 'open at end');
    return trades;
  }
  function stats(trades, bars, from, to) {
    const T = trades.filter(t => t.in >= from && t.in <= to); const w = T.filter(t => t.ret > 0), l = T.filter(t => t.ret <= 0);
    let eq = 1, pk = 1, dd = 0; for (const t of T) { eq *= 1 + t.ret; pk = Math.max(pk, eq); dd = Math.min(dd, eq / pk - 1); }
    const gw = w.reduce((s, t) => s + t.ret, 0), gl = -l.reduce((s, t) => s + t.ret, 0);
    const B = bars.filter(b => (b.d || b.t) >= from && (b.d || b.t) <= to), bh = B.length > 1 ? B[B.length - 1].c / B[0].c - 1 : null;
    return { n: T.length, win: T.length ? w.length / T.length : null, avg: T.length ? T.reduce((s, t) => s + t.ret, 0) / T.length : null,
      avgR: T.length ? T.reduce((s, t) => s + t.R, 0) / T.length : null, pf: gl ? gw / gl : (gw ? Infinity : null), total: eq - 1, maxDD: dd, buyHold: bh,
      exposure: B.length ? T.reduce((s, t) => s + t.bars, 0) / B.length : null };
  }
  // In-sample = first 70% of the history, out-of-sample = last 30% (the part that matters).
  function report(bars, R, opt = {}) {
    const trades = backtest(bars, R, opt), key = b => b.d || b.t, cut = key(bars[Math.floor(bars.length * 0.7)]);
    const all = stats(trades, bars, key(bars[0]), key(bars[bars.length - 1])), is = stats(trades, bars, key(bars[0]), cut), oos = stats(trades, bars, cut, key(bars[bars.length - 1]));
    const pass = oos.n >= 8 && oos.pf != null && oos.pf >= 1.2 && oos.avgR > 0.1 && oos.maxDD > -0.25;
    return { trades, all, is, oos, cut, pass };
  }

  // Pool trades across tickers (each ticker split at its own 70% mark) for a bigger, more honest sample.
  function tradeStats(T) {
    const w = T.filter(t => t.ret > 0), l = T.filter(t => t.ret <= 0), gw = w.reduce((s, t) => s + t.ret, 0), gl = -l.reduce((s, t) => s + t.ret, 0);
    let cum = 0, pk = 0, dd = 0; for (const t of [...T].sort((a, b) => a.out < b.out ? -1 : 1)) { cum += t.R; pk = Math.max(pk, cum); dd = Math.min(dd, cum - pk); } // drawdown in R
    return { n: T.length, win: T.length ? w.length / T.length : null, avg: T.length ? T.reduce((s, t) => s + t.ret, 0) / T.length : null,
      avgR: T.length ? T.reduce((s, t) => s + t.R, 0) / T.length : null, pf: gl ? gw / gl : (gw ? Infinity : null), maxDD: dd };
  }
  function pooled(map, R, opt = {}) {
    const per = {}, isT = [], oosT = [], cuts = [];
    for (const [t, bars] of Object.entries(map)) { if (!bars || bars.length < 120) continue; const r = report(bars, R, opt); per[t] = { all: r.all, oos: r.oos, trades: r.trades.length }; cuts.push(r.cut);
      for (const x of r.trades) (x.in < r.cut ? isT : oosT).push({ ...x, t }); }
    const is = tradeStats(isT), oos = tradeStats(oosT); cuts.sort();
    const gate = oos.n >= 20 && is.n >= 20 && oos.pf != null && oos.pf >= 1.2 && oos.avgR > 0.1 && is.pf != null && is.pf >= 1.0;
    return { per, is, oos, gate, cut: cuts[Math.floor(cuts.length / 2)] || null, trades: [...isT, ...oosT] };
  }

  // ---- the approval funnel (accuracy control) ----
  // 1 works on unseen data, 2 survives double trading costs, 3 beats random trades in the same stocks (not just the
  // market's drift), 4 robust when every setting is nudged +/-20%, 5 deflated Sharpe: still significant after counting how many strategies were tried (Bailey & Lopez de Prado).
  const ncdf = x => { const t = 1 / (1 + 0.2316419 * Math.abs(x)), d = 0.3989423 * Math.exp(-x * x / 2), p = d * t * (0.3193815 + t * (-0.3565638 + t * (1.781478 + t * (-1.821256 + t * 1.330274)))); return x > 0 ? 1 - p : p; };
  function ninv(p) { // Acklam
    const a = [-39.69683028665376, 220.9460984245205, -275.9285104469687, 138.357751867269, -30.66479806614716, 2.506628277459239], b = [-54.47609879822406, 161.5858368580409, -155.6989798598866, 66.80131188771972, -13.28068155288572],
      c = [-0.007784894002430293, -0.3223964580411365, -2.400758277161838, -2.549732539343734, 4.374664141464968, 2.938163982698783], d = [0.007784695709041462, 0.3224671290700398, 2.445134137142996, 3.754408661907416];
    if (p <= 0) return -Infinity; if (p >= 1) return Infinity; const pl = 0.02425;
    if (p < pl) { const q = Math.sqrt(-2 * Math.log(p)); return (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1); }
    if (p > 1 - pl) { const q = Math.sqrt(-2 * Math.log(1 - p)); return -(((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1); }
    const q = p - 0.5, r = q * q; return (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5]) * q / (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1);
  }
  function sharpe(T) { const x = T.map(t => t.ret), n = x.length; if (n < 3) return { sr: 0, n, skew: 0, kurt: 3 };
    const m = x.reduce((s, v) => s + v, 0) / n, sd = Math.sqrt(x.reduce((s, v) => s + (v - m) ** 2, 0) / (n - 1)) || 1e-12;
    const sk = x.reduce((s, v) => s + ((v - m) / sd) ** 3, 0) / n, ku = x.reduce((s, v) => s + ((v - m) / sd) ** 4, 0) / n; return { sr: m / sd, n, skew: sk, kurt: ku }; }
  // Probability the per-trade Sharpe beats what the best of `trials` random strategies would show by luck.
  function deflatedSharpe(T, trials, srVar) {
    const { sr, n, skew, kurt } = sharpe(T); if (n < 10) return { dsr: 0, sr, sr0: null, n };
    const N = Math.max(1, trials | 0), V = srVar != null && srVar > 0 ? srVar : 1 / n, g = 0.5772156649;
    const sr0 = N > 1 ? Math.sqrt(V) * ((1 - g) * ninv(1 - 1 / N) + g * ninv(1 - 1 / (N * Math.E))) : 0;
    const den = Math.sqrt(Math.max(1e-9, 1 - skew * sr + (kurt - 1) / 4 * sr * sr));
    return { dsr: ncdf((sr - sr0) * Math.sqrt(n - 1) / den), sr, sr0, n };
  }
  // Variants with one setting nudged at a time (lengths and stops +/-20%, thresholds +/-10%).
  function jitter(R, max = 12) {
    const out = [], paths = [];
    const walk = (o, path) => { if (Array.isArray(o)) o.forEach((x, i) => walk(x, path.concat(i))); else if (o && typeof o === 'object') {
      if ('k' in o && 'n' in o && o.k !== 'close') paths.push(path); else for (const k of Object.keys(o)) walk(o[k], path.concat(k)); } };
    for (const sd of ['long', 'short']) if (R[sd]) walk(R[sd], [sd]);
    const get = (o, p) => p.reduce((x, k) => x[k], o);
    for (const p of paths) for (const f of [0.8, 1.2]) { const v = JSON.parse(JSON.stringify(R)), x = get(v, p);
      if (x.k === 'num') { const nv = Math.round(10 * (x.n + (f > 1 ? 1 : -1) * Math.max(1, Math.abs(x.n) * 0.1))) / 10; x.n = nv; }
      else { let nv = Math.max(2, Math.round(x.n * f)); if (nv === x.n) nv = x.n + (f > 1 ? 1 : -1); x.n = Math.max(2, nv); }
      out.push(v); }
    for (const f of [0.8, 1.2]) { const v = JSON.parse(JSON.stringify(R)); v.stop = Math.round(10 * (+R.stop || 3) * f) / 10; out.push(v);
      if (+R.target) { const w = JSON.parse(JSON.stringify(R)); w.target = Math.round(10 * R.target * f) / 10; out.push(w); } }
    let seed = 7; const rnd = () => (seed = (seed * 16807) % 2147483647) / 2147483647; // deterministic shuffle
    for (let i = out.length - 1; i > 0; i--) { const j = Math.floor(rnd() * (i + 1)); [out[i], out[j]] = [out[j], out[i]]; }
    return out.slice(0, max);
  }
  // Edge over random: each trade vs random trades in the same stock, same side, same holding time.
  // Strips out what a rising market (or a list of stocks that already went up) hands every long strategy for free.
  function edgeVsRandom(map, T, cost, k = 5) {
    const idx = {}; for (const [t, b] of Object.entries(map)) { const m = new Map(); b.forEach((x, i) => m.set(x.d || x.t, i)); idx[t] = m; }
    let seed = 11; const rnd = () => (seed = (seed * 16807) % 2147483647) / 2147483647, diffs = [];
    for (const tr of T) { const b = map[tr.t], h = Math.max(1, tr.bars); if (!b || b.length < h + 60) continue; let s = 0, c = 0;
      for (let j = 0; j < k; j++) { const i = 50 + Math.floor(rnd() * (b.length - h - 51)), o = b[i].o, x = b[i + h].c; if (!(o > 0)) continue;
        s += (tr.side === 'short' ? o / x - 1 : x / o - 1) - cost / 100; c++; }
      if (c) diffs.push(tr.ret - s / c); }
    const n = diffs.length; if (n < 10) return { edge: null, t: 0, n };
    const m = diffs.reduce((a, v) => a + v, 0) / n, sd = Math.sqrt(diffs.reduce((a, v) => a + (v - m) ** 2, 0) / (n - 1)) || 1e-12;
    return { edge: m, t: m / (sd / Math.sqrt(n)), n };
  }
  function curve(T, pts = 120) { const s = [...T].sort((a, b) => a.out < b.out ? -1 : 1); let c = 0; const o = s.map(t => [t.out, Math.round(100 * (c += t.R)) / 100]);
    if (o.length <= pts) return o; const step = o.length / pts, r = []; for (let i = 0; i < pts; i++) r.push(o[Math.floor(i * step)]); r.push(o[o.length - 1]); return r; }
  function funnel(map, R, opt = {}) {
    const cost = opt.cost == null ? DEFAULT_COST : +opt.cost, trials = Math.max(1, opt.trials || 10);
    const base = pooled(map, R, { cost }), st = { oos: base.gate, costs: false, edge: false, robust: false, dsr: false };
    const c2 = pooled(map, R, { cost: 2 * cost }); st.costs = c2.oos.n >= 20 && c2.oos.pf != null && c2.oos.pf >= 1.1 && c2.oos.avgR > 0.05 && c2.is.pf != null && c2.is.pf >= 1.0;
    const E = edgeVsRandom(map, base.trades, cost); st.edge = E.edge != null && E.edge > 0 && E.t >= 2;
    const vars = opt.skipRobust ? [] : jitter(R, opt.variants || 12).map(v => pooled(map, v, { cost }));
    const holds = vars.filter(v => v.oos.n >= 10 && v.oos.pf != null && v.oos.pf >= 1.05 && v.oos.avgR > 0).length;
    const share = vars.length ? holds / vars.length : 0; st.robust = vars.length > 0 && share >= 0.7;
    const D = deflatedSharpe(base.trades, trials, opt.srVar); st.dsr = D.dsr >= 0.95;
    const order = ['oos', 'costs', 'edge', 'robust', 'dsr'], failed = order.find(k => !st[k]) || null;
    return { ...base, cost, cost2: { is: c2.is, oos: c2.oos }, edge: E, robust: { share, holds, of: vars.length }, dsr: { ...D, trials }, stages: st, failed,
      pass: !failed, curves: { base: curve(base.trades), variants: vars.map(v => curve(v.trades, 60)), cut: base.cut } };
  }
  // reportMulti keeps its old shape; `pass` now means "approved by the whole funnel".
  function reportMulti(map, R, opt = {}) { return opt.quick ? (r => ({ ...r, pass: r.gate }))(pooled(map, R, opt)) : funnel(map, R, opt); }

  // Ready-made strategies (all editable). Stops are % from entry.
  const C = (a, op, b) => ({ a, op, b }), cl = { k: 'close' }, sma = n => ({ k: 'sma', n }), ema = n => ({ k: 'ema', n }), rsi = n => ({ k: 'rsi', n }), num = n => ({ k: 'num', n }), adx = n => ({ k: 'adx', n }), hhv = n => ({ k: 'hhv', n }), llv = n => ({ k: 'llv', n });
  const TEMPLATES = [
    { name: 'EMA 9/21 trend cross', rules: { side: 'long', stop: 4, target: 0, opp: false, long: { entry: [[C(ema(9), 'xa', ema(21)), C(cl, '>', sma(200))]], exit: [[C(ema(9), 'xb', ema(21))]] } } },
    { name: 'Trend + ADX + RSI (video style)', rules: { side: 'both', stop: 3, target: 0, opp: true, long: { entry: [[C(cl, '>', ema(200)), C(ema(50), '>', ema(200)), C(adx(14), '>', num(20)), C(rsi(14), 'xa', num(50))]], exit: [[C(rsi(14), '>', num(70))], [C(cl, '<', ema(50))]] },
      short: { entry: [[C(cl, '<', ema(200)), C(ema(50), '<', ema(200)), C(adx(14), '>', num(20)), C(rsi(14), 'xb', num(50))]], exit: [[C(rsi(14), '<', num(30))], [C(cl, '>', ema(50))]] } } },
    { name: '55-day breakout', rules: { side: 'long', stop: 6, target: 0, opp: false, long: { entry: [[C(cl, 'xa', hhv(55))]], exit: [[C(cl, 'xb', llv(20))]] } } },
    { name: 'RSI(2) pullback in uptrend', rules: { side: 'long', stop: 5, target: 0, opp: false, long: { entry: [[C(rsi(2), '<', num(10)), C(cl, '>', sma(200))]], exit: [[C(rsi(2), '>', num(70))]] } } },
    { name: 'Golden cross', rules: { side: 'long', stop: 8, target: 0, opp: false, long: { entry: [[C(sma(50), 'xa', sma(200))]], exit: [[C(sma(50), 'xb', sma(200))]] } } },
    { name: 'Pullback to 20-day in uptrend', rules: { side: 'long', stop: 4, target: 8, opp: false, long: { entry: [[C(cl, 'xa', ema(20)), C(ema(20), '>', sma(50)), C(sma(50), '>', sma(200))]], exit: [[C(cl, 'xb', sma(50))]] } } },
    { name: 'Oversold bounce (RSI 30)', rules: { side: 'long', stop: 5, target: 6, opp: false, long: { entry: [[C(rsi(14), 'xa', num(30))]], exit: [[C(rsi(14), '>', num(60))]] } } },
    { name: 'Trend-down short (EMA 9/21)', rules: { side: 'short', stop: 4, target: 0, opp: false, short: { entry: [[C(ema(9), 'xb', ema(21)), C(cl, '<', sma(200))]], exit: [[C(ema(9), 'xa', ema(21))]] } } },
    { name: '20-day breakdown short', rules: { side: 'short', stop: 5, target: 0, opp: false, short: { entry: [[C(cl, 'xb', llv(20)), C(cl, '<', sma(50))]], exit: [[C(cl, 'xa', hhv(10))]] } } },
    { name: 'Downtrend rally fade (RSI 60)', rules: { side: 'short', stop: 4, target: 5, opp: false, short: { entry: [[C(rsi(14), 'xb', num(60)), C(cl, '<', sma(200))]], exit: [[C(rsi(14), '<', num(35))]] } } },
  ];
  const api = { backtest, report, reportMulti, pooled, funnel, edgeVsRandom, jitter, deflatedSharpe, sharpe, tradeStats, stats, signalsNow, describe, TEMPLATES, IND, OPS, series, DEFAULT_COST };
  root.TOSStrat = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof globalThis !== 'undefined' ? globalThis : this);
