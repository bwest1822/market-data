// Strategy factory: tests many variations of the TradeOS strategy templates across the stock universe and runs each
// through the approval funnel (unseen data -> double costs -> beats random trades -> +/-20% settings -> deflated Sharpe). Survivors go to
// data/strategy_bank.json, which the TradeOS app shows as the strategy bank. Research only: nothing is traded.
//   node scripts/factory.js            (GitHub Actions: factory.yml, nightly)
const fs = require('fs'), path = require('path');
const T = require('./strategy.js');

const SKIP = new Set(['DIA', 'GLD', 'HYG', 'TLT', 'UUP', 'VIXY', 'IWM']);           // not stocks we swing (keep SPY/QQQ)
const BARS = 1260;                                                                  // ~5 years of daily bars, same as the app
const dir = path.join(__dirname, '..', 'data');
const load = f => fs.readFileSync(path.join(dir, f), 'utf8').trim().split('\n').slice(1).map(l => { const [d, o, h, lo, c] = l.split(','); return { d, o: +o, h: +h, l: +lo, c: +c }; })
  .filter(b => b.c > 0 && b.o > 0).slice(-BARS);
const map = {};
for (const f of fs.readdirSync(dir)) { const t = f.replace(/\.csv$/, ''); if (!f.endsWith('.csv') || !/^[A-Z.]+$/.test(t) || SKIP.has(t) || t.startsWith('XL')) continue;
  const b = load(f); if (b.length >= 500) map[t] = b; }

// The grid: every template with its lengths scaled x0.75 / x1 / x1.25 and its stop x0.75 / x1 / x1.5.
const scaleLens = (R, f) => { const v = JSON.parse(JSON.stringify(R));
  const walk = o => { if (Array.isArray(o)) o.forEach(walk); else if (o && typeof o === 'object') { if ('k' in o && 'n' in o && !['close', 'num'].includes(o.k)) o.n = Math.max(2, Math.round(o.n * f)); else Object.values(o).forEach(walk); } };
  walk(v.long); walk(v.short); return v; };
const trials = [];
for (const tp of T.TEMPLATES) for (const lf of [0.75, 1, 1.25]) for (const sf of [0.75, 1, 1.5]) {
  const R = scaleLens(tp.rules, lf); R.stop = Math.round(10 * tp.rules.stop * sf) / 10;
  const tag = [lf !== 1 ? `lengths x${lf}` : null, sf !== 1 ? `stop ${R.stop}%` : null].filter(Boolean).join(', ');
  trials.push({ name: tag ? `${tp.name} (${tag})` : tp.name, template: tp.name, rules: R });
}

const t0 = Date.now();
// Pass 1: quick pooled test of every trial.
const quick = trials.map(x => ({ ...x, r: T.pooled(map, x.rules) }));
// How much luck to discount: Sharpe spread among the settings tried for the same idea (per-trade Sharpes of
// different ideas are not comparable: a golden cross holds for months, an RSI(2) dip for days), never less than
// the noise of a single estimate (1/trades). The number of tries counted is every trial in the run.
const fam = {}; for (const x of quick) (fam[x.template] = fam[x.template] || []).push(T.sharpe(x.r.trades).sr);
const famVar = Object.fromEntries(Object.entries(fam).map(([k, a]) => { const m = a.reduce((s, v) => s + v, 0) / a.length; return [k, a.reduce((s, v) => s + (v - m) ** 2, 0) / Math.max(1, a.length - 1)]; }));
const srVar = Object.values(famVar).reduce((s, v) => s + v, 0) / Object.keys(famVar).length;
// Pass 2: full funnel, only for trials that cleared the unseen-data gate.
const results = quick.map(x => x.r.gate ? { ...x, f: T.funnel(map, x.rules, { trials: trials.length, srVar: Math.max(famVar[x.template], 1 / Math.max(1, x.r.trades.length)) }) } : { ...x, f: null });
const cnt = { tested: trials.length, oos: 0, costs: 0, edge: 0, robust: 0, dsr: 0, approved: 0 };
for (const x of results) { if (!x.f) continue; const s = x.f.stages; cnt.oos++; if (s.costs) cnt.costs++; if (s.costs && s.edge) cnt.edge++; if (s.costs && s.edge && s.robust) cnt.robust++; if (x.f.pass) cnt.dsr++; if (x.f.pass) cnt.approved++; }

const slim = st => st && { n: st.n, win: st.win, avgR: st.avgR, pf: st.pf === Infinity ? 'Infinity' : st.pf, maxDD: st.maxDD };
const row = x => ({ name: x.name, template: x.template, rules: x.rules, stage: x.f ? (x.f.failed || 'approved') : 'oos',
  is: slim((x.f || x.r).is), oos: slim((x.f || x.r).oos), cost2: x.f ? slim(x.f.cost2.oos) : null, robust: x.f ? x.f.robust : null, edge: x.f ? { pct: x.f.edge.edge != null ? Math.round(10000 * x.f.edge.edge) / 100 : null, t: Math.round(100 * x.f.edge.t) / 100 } : null,
  dsr: x.f ? { p: Math.round(1000 * x.f.dsr.dsr) / 1000, sr: Math.round(1000 * x.f.dsr.sr) / 1000, sr0: x.f.dsr.sr0 != null ? Math.round(1000 * x.f.dsr.sr0) / 1000 : null } : null,
  curves: x.f && x.f.pass ? x.f.curves : undefined });
const rank = { approved: 0, dsr: 1, robust: 2, edge: 3, costs: 4, oos: 5 };
const ordered = results.map(row).sort((a, b) => rank[a.stage] - rank[b.stage] || ((+b.oos.pf || 0) - (+a.oos.pf || 0)));
const bank = { generated: new Date().toISOString(), data_through: map.SPY ? map.SPY[map.SPY.length - 1].d : null, universe: Object.keys(map).length, bars: BARS,
  cost_pct_round_trip: T.DEFAULT_COST, trials: trials.length, sr_var: srVar, funnel: cnt,
  approved: ordered.filter(x => x.stage === 'approved'), near: ordered.filter(x => x.stage !== 'approved').slice(0, 12).map(x => ({ ...x, curves: undefined })),
  seconds: Math.round((Date.now() - t0) / 1000) };
fs.writeFileSync(path.join(dir, 'strategy_bank.json'), JSON.stringify(bank));
console.log(`universe ${bank.universe} · trials ${cnt.tested} · unseen ${cnt.oos} · costs ${cnt.costs} · edge ${cnt.edge} · robust ${cnt.robust} · deflated Sharpe ${cnt.dsr} · approved ${cnt.approved} · ${bank.seconds}s`);
for (const x of bank.approved) console.log('APPROVED', x.name, 'OOS PF', (+x.oos.pf).toFixed(2), 'n', x.oos.n, 'edge', x.edge.pct + '%', 't', x.edge.t, 'DSR', x.dsr.p);
