"""Book B: options playbook research -- BUY premium vs SELL premium on the index ETFs, same funnel as the factory.

Why index ETFs: they have the deepest option chains, and SPY has a real implied-volatility history (the VIX, since
1990). QQQ and IWM use the VIX scaled by their realized volatility relative to SPY's, so their results are labeled
"modeled IV" and are only a cross-check.

Pricing: Black-Scholes on daily closes. ATM IV = 0.90 x VIX (the VIX runs a little above 30-day ATM IV), plus a
put skew (OTM puts priced richer, OTM calls a bit cheaper). Costs per leg per side: index ETFs max(1% of the option, 0.004% of
the stock) half-spread, single stocks max(2.5%, 0.012%), plus a commission; strikes are continuous because the
price history is split/dividend-adjusted. Stops and targets are checked at the daily close, so gaps are
included but intraday swings are not. Each structure holds one position per ticker at a time.

Every strategy goes through the same gates the factory uses:
  1. in-sample (before 2016) and out-of-sample (2016 on) both profitable after costs;
  2. still profitable out-of-sample with double costs;
  3. still profitable with no skew AND with IV 10% cheaper (model risk);
  4. +/- settings (short delta, days to expiry) mostly still profitable;
  5. at least 60 out-of-sample trades.
Survivors are ranked by out-of-sample return per unit of risk.

  python3 scripts/book_b.py backtest   -> data/book_b_stats.json (add --trades for data/book_b_trades.csv)
  python3 scripts/book_b.py live       -> data/book_b_live.json (today's Book B read for SPY/QQQ/IWM; private, not committed)

VIX history: data/VIX.csv, refreshed nightly from https://github.com/datasets/finance-vix (CBOE daily VIX).

Research only: this file never sends orders.
"""
import csv, json, math, os, sys, datetime as dt
from statistics import NormalDist

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, 'data')
VIX_PATH = os.environ.get('VIX_CSV', os.path.join(DATA, 'VIX.csv'))
ND = NormalDist()
R_RATE = 0.03
OOS = '2016-01-01'
TICKERS = ['SPY', 'QQQ', 'IWM']
VERSION = '1.0.0'


# ------------------------------------------------------------------ data ------------------------------------
def load(t):
    rows = list(csv.DictReader(open(os.path.join(DATA, f'{t}.csv'))))
    return [(r['date'], float(r['open']), float(r['high']), float(r['low']), float(r['close'])) for r in rows if float(r['close']) > 0]


def load_vix():
    out = {}
    for r in csv.DictReader(open(VIX_PATH)):
        k = {kk.lower(): v for kk, v in r.items()}
        try: out[k['date'][:10]] = float(k['close'])
        except (ValueError, KeyError): pass
    return out


def sma(x, n):
    out, s = [None] * len(x), 0.0
    for i, v in enumerate(x):
        s += v
        if i >= n: s -= x[i - n]
        if i >= n - 1: out[i] = s / n
    return out


def rsi(x, n=2):
    out = [None] * len(x); ag = al = 0.0
    for i in range(1, len(x)):
        ch = x[i] - x[i - 1]; g, l = max(ch, 0), max(-ch, 0)
        if i <= n: ag += g / n; al += l / n
        else: ag = (ag * (n - 1) + g) / n; al = (al * (n - 1) + l) / n
        if i >= n: out[i] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
    return out


def rvol(c, n):
    out = [None] * len(c)
    lr = [0.0] + [math.log(c[i] / c[i - 1]) for i in range(1, len(c))]
    for i in range(n, len(c)):
        w = lr[i - n + 1:i + 1]; m = sum(w) / n
        out[i] = math.sqrt(sum((v - m) ** 2 for v in w) / (n - 1) * 252)
    return out


def build(t, vix, spy_rv60=None, extra=None):
    b = load(t); d = [x[0] for x in b]; c = [x[4] for x in b]
    if extra and extra.get(t) and extra[t][0] > d[-1]:   # today's closing print before the official daily bar lands
        d.append(extra[t][0]); c.append(extra[t][1])
    f = dict(d=d, c=c, s200=sma(c, 200), s50=sma(c, 50), r2=rsi(c, 2), rv20=rvol(c, 20), rv60=rvol(c, 60))
    iv = []
    for i, day in enumerate(d):
        v = vix.get(day)
        if v is None and i == len(d) - 1 and extra: v = vix[max(vix)]   # today's VIX isn't published yet: use the latest
        if v is None or f['rv60'][i] is None: iv.append(None); continue
        if t == 'SPY' or spy_rv60 is None: iv.append(v / 100)
        else:
            s = spy_rv60.get(day)
            iv.append(v / 100 * (f['rv60'][i] / s) if s else None)
    f['etf'] = t in ETFS
    f['vix'] = iv   # the ticker's 30-day implied-vol index (real for SPY, scaled for the others)
    f['s50_slope'] = [None if (i < 5 or f['s50'][i] is None or f['s50'][i - 5] is None) else f['s50'][i] / f['s50'][i - 5] - 1 for i in range(len(c))]
    return f


# ------------------------------------------------------------------ pricing -----------------------------------
SKEW_PUT, SKEW_CALL = -0.18, -0.06    # relative IV change per unit of standardized moneyness (ln(K/S)/(iv*sqrt(T)))


def iv_at(atm, S, K, T, skew=True):
    if not skew or T <= 1e-6 or K <= 0: return atm
    m = math.log(K / S) / (atm * math.sqrt(T))
    return max(0.03, atm * (1 + (SKEW_PUT if m < 0 else SKEW_CALL) * m))


def bs(S, K, T, v, call):
    if T <= 1e-6: return max(0.0, (S - K) if call else (K - S))
    d1 = (math.log(S / K) + (R_RATE + v * v / 2) * T) / (v * math.sqrt(T)); d2 = d1 - v * math.sqrt(T)
    return S * ND.cdf(d1) - K * math.exp(-R_RATE * T) * ND.cdf(d2) if call else K * math.exp(-R_RATE * T) * ND.cdf(-d2) - S * ND.cdf(-d1)


def strike_for_delta(S, T, v, delta, call):
    z = ND.inv_cdf(delta if call else 1 - delta)
    return S * math.exp(-(z * v * math.sqrt(T)) + (R_RATE + v * v / 2) * T)


def strike_step(S):
    return 0.5 if S < 100 else 1.0 if S < 500 else 5.0


def rnd(K, S):
    # prices are split/dividend-adjusted, so real strike grids don't apply historically: strikes stay continuous
    return K


class Leg:
    def __init__(self, K, call, qty): self.K, self.call, self.qty = K, call, qty   # qty +1 long, -1 short


def price_legs(legs, S, T, atm, skew):
    return [bs(S, L.K, T, iv_at(atm, S, L.K, T, skew), L.call) for L in legs]


ETFS = {'SPY', 'QQQ', 'IWM', 'DIA'}


def leg_cost(p, S, cost_mult, etf=True):
    # half-spread + commission per leg per side, scaled to the (adjusted) price so old, low prices aren't distorted:
    # index ETFs: max(1% of the option, 0.004% of the stock) ~ a 1-3 cent SPY spread; single stocks: max(2.5%, 0.012%)
    hs = max(0.01 * p, 0.00004 * S) if etf else max(0.025 * p, 0.00012 * S)
    return cost_mult * (hs + 0.00001 * S)


# ------------------------------------------------------------------ structures ------------------------------
def make(kind, S, T, atm, p, skew):
    """Return legs for a structure. p holds delta/width settings."""
    def K(delta, call):
        # find the strike for this delta at the skewed IV (two passes are plenty)
        k = strike_for_delta(S, T, atm, delta, call)
        k = strike_for_delta(S, T, iv_at(atm, S, k, T, skew), delta, call)
        return rnd(k, S)
    w = S * p.get('width', 0.03)
    if kind == 'long_call': return [Leg(K(p['delta'], True), True, 1)]
    if kind == 'long_put': return [Leg(K(p['delta'], False), False, 1)]
    if kind == 'call_debit':
        k1 = K(p['delta'], True); k2 = K(p['short_delta'], True)
        if k2 <= k1: k2 = k1 * 1.01
        return [Leg(k1, True, 1), Leg(k2, True, -1)]
    if kind == 'put_debit':
        k1 = K(p['delta'], False); k2 = K(p['short_delta'], False)
        if k2 >= k1: k2 = k1 * 0.99
        return [Leg(k1, False, 1), Leg(k2, False, -1)]
    if kind == 'put_credit':
        ks = K(p['delta'], False); return [Leg(ks, False, -1), Leg(ks - w, False, 1)]
    if kind == 'call_credit':
        ks = K(p['delta'], True); return [Leg(ks, True, -1), Leg(ks + w, True, 1)]
    if kind == 'condor':
        kp = K(p['delta'], False); kc = K(p['delta'], True)
        return [Leg(kp, False, -1), Leg(kp - w, False, 1), Leg(kc, True, -1), Leg(kc + w, True, 1)]
    raise ValueError(kind)


def credit_structure(kind): return kind in ('put_credit', 'call_credit', 'condor')


# ------------------------------------------------------------------ entries / exits --------------------------
def entry_ok(rule, f, i):
    c, s200, s50, r2, sl = f['c'][i], f['s200'][i], f['s50'][i], f['r2'][i], f['s50_slope'][i]
    iv, rv = f['vix'][i], f['rv20'][i]
    if None in (s200, s50, r2, sl, iv, rv): return False
    up = c > s200
    rich = iv * 0.9 > rv * 1.10           # ATM IV at least 10% over 20-day realized
    if rule == 'always': return True
    if rule == 'rich': return rich
    if rule == 'trend_up': return up
    if rule == 'trend_dn': return (not up) and sl < 0
    if rule == 'not_up': return not up
    if rule == 'rich_up': return rich and up
    if rule == 'rich_dn': return rich and (not up)
    if rule == 'pullback': return up and r2 < 10                      # the factory's approved signal
    if rule == 'overbought_dn': return (not up) and r2 > 90
    if rule == 'chop': return abs(c / s50 - 1) < 0.03 and abs(sl) < 0.01
    if rule == 'rich_chop': return rich and abs(c / s50 - 1) < 0.03 and abs(sl) < 0.01
    raise ValueError(rule)


def signal_exit(rule, f, i):
    r2 = f['r2'][i]
    if rule == 'pullback': return r2 is not None and r2 > 70
    if rule == 'overbought_dn': return r2 is not None and r2 < 30
    return False


def run(f, s, cost_mult=1.0, skew=True, iv_mult=1.0, start=None, end=None):
    etf = f.get('etf', True)
    """Simulate one strategy on one ticker. Returns a list of trades (dict)."""
    d, c = f['d'], f['c']; trades = []; i = 0; n = len(c)
    kind, rule, dte, p = s['kind'], s['rule'], s['dte'], s['p']
    credit = credit_structure(kind)
    while i < n - 1:
        if (start and d[i] < start) or f['vix'][i] is None or not entry_ok(rule, f, i): i += 1; continue
        if end and d[i] >= end: break
        S0 = c[i]; atm = 0.9 * f['vix'][i] * iv_mult; T0 = dte / 365
        legs = make(kind, S0, T0, atm, p, skew)
        px = price_legs(legs, S0, T0, atm, skew)
        net0 = sum(L.qty * q for L, q in zip(legs, px))          # >0 debit paid, <0 credit received
        cost_in = sum(leg_cost(q, S0, cost_mult, etf) for q in px)
        if credit:
            cr = -net0
            width = max(abs(legs[0].K - legs[1].K), abs(legs[-2].K - legs[-1].K)) if len(legs) == 4 else abs(legs[0].K - legs[1].K)
            if cr <= 0.05 * width: i += 1; continue               # not worth selling
            risk = width - cr + cost_in
        else:
            if net0 <= 0.05: i += 1; continue
            risk = net0 + cost_in
        j = i; why = 'expiry'
        while True:
            j += 1
            if j >= n: j = n - 1; why = 'end'; break
            held = (dt.date.fromisoformat(d[j]) - dt.date.fromisoformat(d[i])).days
            T = max(0.0, (dte - held) / 365)
            atm_j = 0.9 * (f['vix'][j] if f['vix'][j] is not None else f['vix'][i]) * iv_mult
            pj = price_legs(legs, c[j], T, atm_j, skew)
            val = sum(L.qty * q for L, q in zip(legs, pj))      # value of the position if closed now (before costs)
            pnl = (val - net0)
            if credit:
                if pnl >= p.get('take', 0.5) * (-net0): why = 'take profit'; break
                if -pnl >= p.get('stop', 2.0) * (-net0): why = 'stop'; break
                if dte - held <= p.get('exit_dte', 21): why = 'time'; break
            else:
                if s.get('stock_stop') and (c[j] / S0 - 1) * (1 if legs[0].call else -1) <= -s['stock_stop']: why = 'stock stop'; break
                if signal_exit(rule, f, j): why = 'signal exit'; break
                if p.get('take') and pnl >= p['take'] * net0: why = 'take profit'; break
                if held >= s.get('max_days', 10): why = 'time'; break
            if T <= 0: why = 'expiry'; break
        cost_out = sum(leg_cost(q, c[j], cost_mult, etf) for q in pj) if T > 0 else 0.0
        pnl_net = pnl - cost_in - cost_out
        trades.append(dict(entry=d[i], exit=d[j], days=j - i, why=why, S=round(S0, 2), risk=round(risk, 4),
                           pnl=round(pnl_net, 4), R=round(pnl_net / risk, 4)))
        i = j + 1
    return trades


# ------------------------------------------------------------------ strategy grid -----------------------------
def grid():
    S = []
    def add(name, side, kind, rule, dte, p, **kw): S.append(dict(name=name, side=side, kind=kind, rule=rule, dte=dte, p=p, **kw))
    # SELL premium: defined-risk spreads, 50% take, 2x stop, out by 21 DTE (or half the time for short-dated)
    for rule, lab in [('always', 'every time flat'), ('rich', 'IV rich'), ('trend_up', 'above 200-day'), ('rich_up', 'IV rich + above 200-day'),
                      ('pullback', 'on the RSI(2) pullback signal')]:
        add(f'Sell put spread 0.20Δ, 35 DTE ({lab})', 'sell', 'put_credit', rule, 35, dict(delta=0.20, width=0.03, take=0.5, stop=2.0, exit_dte=21))
        add(f'Sell put spread 0.30Δ, 14 DTE ({lab})', 'sell', 'put_credit', rule, 14, dict(delta=0.30, width=0.02, take=0.5, stop=2.0, exit_dte=3))
    for rule, lab in [('always', 'every time flat'), ('rich', 'IV rich'), ('trend_dn', 'downtrend'), ('rich_dn', 'IV rich + below 200-day'),
                      ('overbought_dn', 'on the overbought-in-downtrend signal')]:
        add(f'Sell call spread 0.20Δ, 35 DTE ({lab})', 'sell', 'call_credit', rule, 35, dict(delta=0.20, width=0.03, take=0.5, stop=2.0, exit_dte=21))
    for rule, lab in [('always', 'every time flat'), ('rich', 'IV rich'), ('not_up', 'below 200-day'), ('chop', 'chop'), ('rich_chop', 'IV rich + chop')]:
        add(f'Iron condor 0.16Δ, 35 DTE ({lab})', 'sell', 'condor', rule, 35, dict(delta=0.16, width=0.03, take=0.5, stop=2.0, exit_dte=21))
    # BUY premium: on the factory's approved signal (and its short-side mirror), exits mirror the stock rules
    for kind, lab, p in [('long_call', 'Buy 0.50Δ call', dict(delta=0.50)), ('long_call', 'Buy 0.70Δ call', dict(delta=0.70)),
                         ('call_debit', 'Buy call debit spread 0.50/0.25Δ', dict(delta=0.50, short_delta=0.25))]:
        for dte in (7, 30):
            add(f'{lab}, {dte} DTE (on the RSI(2) pullback signal)', 'buy', kind, 'pullback', dte, p, stock_stop=0.05, max_days=10)
    for kind, lab, p in [('long_put', 'Buy 0.50Δ put', dict(delta=0.50)), ('put_debit', 'Buy put debit spread 0.50/0.25Δ', dict(delta=0.50, short_delta=0.25))]:
        for dte in (7, 30):
            add(f'{lab}, {dte} DTE (on the overbought-in-downtrend signal)', 'buy', kind, 'overbought_dn', dte, p, stock_stop=0.05, max_days=10)
    for kind, lab, p in [('long_call', 'Buy 0.50Δ call', dict(delta=0.50)), ('long_put', 'Buy 0.50Δ put', dict(delta=0.50))]:
        add(f'{lab}, 30 DTE (every time flat, baseline)', 'buy', kind, 'always', 30, p, max_days=10)
    return S


def variants(s):
    """+/- settings for the robustness gate."""
    out = []
    p = s['p']
    for dd in (-0.05, 0.05):
        q = dict(p); q['delta'] = round(p['delta'] + dd, 2)
        if 'short_delta' in q: q['short_delta'] = round(p['short_delta'] + dd / 2, 2)
        out.append(dict(s, p=q))
    for f in (0.75, 1.3):
        out.append(dict(s, dte=max(5, round(s['dte'] * f))))
    return out


# ------------------------------------------------------------------ stats -------------------------------------
def stats(tr):
    if not tr: return dict(n=0)
    R = [t['R'] for t in tr]; n = len(R); m = sum(R) / n
    sd = math.sqrt(sum((x - m) ** 2 for x in R) / (n - 1)) if n > 1 else 0.0
    gw = sum(x for x in R if x > 0); gl = -sum(x for x in R if x < 0)
    eq = pk = dd = 0.0
    for x in sorted(tr, key=lambda t: t['entry']):
        eq += x['R']; pk = max(pk, eq); dd = min(dd, eq - pk)
    yrs = max(0.5, (dt.date.fromisoformat(tr[-1]['exit']) - dt.date.fromisoformat(tr[0]['entry'])).days / 365.25)
    return dict(n=n, win=round(100 * sum(1 for x in R if x > 0) / n, 1), avgR=round(m, 3), pf=round(gw / gl, 2) if gl else 99.0,
                sr=round(m / sd, 3) if sd else 0.0, t=round(m / sd * math.sqrt(n), 2) if sd else 0.0, maxDD_R=round(dd, 2),
                worstR=round(min(R), 2), perYear_R=round(sum(R) / yrs, 2), trades_per_year=round(n / yrs, 1))


def crisis(tr):
    out = {}
    for lab, a, b in [('2008', '2008-09-01', '2009-03-31'), ('2020', '2020-02-15', '2020-04-30'), ('2022', '2022-01-01', '2022-10-31')]:
        w = [t['R'] for t in tr if a <= t['entry'] <= b]
        out[lab] = round(sum(w), 2) if w else None
    return out


def backtest():
    vix = load_vix()
    spy = build('SPY', vix)
    spy_rv = {d: v for d, v in zip(spy['d'], spy['rv60']) if v}
    F = {'SPY': spy}
    for t in TICKERS[1:]:
        if os.path.exists(os.path.join(DATA, f'{t}.csv')): F[t] = build(t, vix, spy_rv)
    res, all_rows = [], []
    for s in grid():
        r = dict(name=s['name'], side=s['side'], kind=s['kind'], rule=s['rule'], dte=s['dte'], p=s['p'])
        spy_tr = run(F['SPY'], s)
        is_, oos = [t for t in spy_tr if t['entry'] < OOS], [t for t in spy_tr if t['entry'] >= OOS]
        r['spy_is'], r['spy_oos'] = stats(is_), stats(oos)
        r['spy_oos_cost2'] = stats(run(F['SPY'], s, cost_mult=2.0, start=OOS))
        r['spy_oos_noskew'] = stats(run(F['SPY'], s, skew=False, start=OOS))
        r['spy_oos_cheapiv'] = stats(run(F['SPY'], s, iv_mult=0.9, start=OOS))
        vs = [stats(run(F['SPY'], v, start=OOS)) for v in variants(s)]
        r['robust'] = dict(held=sum(1 for v in vs if v.get('n') and v['avgR'] > 0), of=len(vs))
        r['crisis'] = crisis(spy_tr)
        r['modeled'] = {t: stats(run(F[t], s, start=OOS)) for t in F if t != 'SPY'}
        g = dict(
            profitable_both=bool(r['spy_is'].get('n') and r['spy_is']['avgR'] > 0 and r['spy_oos'].get('n') and r['spy_oos']['avgR'] > 0),
            double_costs=bool(r['spy_oos_cost2'].get('n') and r['spy_oos_cost2']['avgR'] > 0),
            model_risk=bool(r['spy_oos_noskew'].get('n') and r['spy_oos_noskew']['avgR'] > 0 and r['spy_oos_cheapiv'].get('n') and r['spy_oos_cheapiv']['avgR'] > 0),
            robust=r['robust']['held'] >= 3,
            sample=r['spy_oos'].get('n', 0) >= 60)
        r['gates'] = g; r['approved'] = all(g.values())
        res.append(r)
        for t in spy_tr: all_rows.append(dict(strategy=s['name'], ticker='SPY', **t))
        print(f"{'OK ' if r['approved'] else '   '}{s['name'][:78]:78s} OOS n={r['spy_oos'].get('n',0):4d} avgR={r['spy_oos'].get('avgR',0):+.3f} pf={r['spy_oos'].get('pf',0):5.2f} R/yr={r['spy_oos'].get('perYear_R',0):+6.2f} DD={r['spy_oos'].get('maxDD_R',0):6.2f}", flush=True)
    res.sort(key=lambda r: (not r['approved'], -(r['spy_oos'].get('sr', 0) or 0)))
    best = {side: next((r for r in res if r['approved'] and r['side'] == side), None) for side in ('buy', 'sell')}
    out = dict(generated=dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%dT%H:%MZ'), version=VERSION,
               data_through=spy['d'][-1], oos_start=OOS, iv_source='VIX daily close (real implied vol for SPY); QQQ/IWM scaled by realized vol vs SPY',
               assumptions='Black-Scholes on daily closes; ATM IV = 0.9 x VIX with put skew; costs scaled to price (ETF ~1-3c spread, stocks wider) per leg per side; continuous strikes on adjusted prices; exits checked at the close; one position per strategy at a time.',
               strategies=res, best_buy=best['buy']['name'] if best['buy'] else None, best_sell=best['sell']['name'] if best['sell'] else None)
    json.dump(out, open(os.path.join(DATA, 'book_b_stats.json'), 'w'), indent=1)
    if '--trades' in sys.argv:   # every SPY trade, for inspection (large; not committed)
        with open(os.path.join(DATA, 'book_b_trades.csv'), 'w', newline='') as fh:
            w = csv.DictWriter(fh, fieldnames=list(all_rows[0].keys())); w.writeheader(); w.writerows(all_rows)
    print('best buy :', out['best_buy']); print('best sell:', out['best_sell'])


# ------------------------------------------------------------------ live read ---------------------------------
def live():
    """Which approved Book B strategies have their entry condition true at the latest close, with indicative strikes."""
    st = json.load(open(os.path.join(DATA, 'book_b_stats.json')))
    extra = {}
    pm = os.path.join(DATA, 'premarket.json')
    if os.path.exists(pm):
        for t, q in json.load(open(pm)).get('quotes', {}).items():
            if t in TICKERS and q.get('last') and q.get('ts'): extra[t] = (q['ts'][:10], float(q['last']))
    vix = load_vix(); spy = build('SPY', vix, extra=extra); spy_rv = {d: v for d, v in zip(spy['d'], spy['rv60']) if v}
    opts = {}
    op = os.path.join(DATA, 'options.json')
    if os.path.exists(op): opts = json.load(open(op)).get('tickers', {})
    G = {s['name']: s for s in grid()}
    out = dict(generated=dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%dT%H:%MZ'), version=VERSION, ideas=[], watch=[])
    for t in TICKERS:
        f = spy if t == 'SPY' else build(t, vix, spy_rv, extra=extra)
        i = len(f['c']) - 1
        while i > 0 and f['vix'][i] is None: i -= 1
        out.setdefault('asof', {})[t] = f['d'][i]
        out.setdefault('state', {})[t] = dict(close=round(f['c'][i], 2), above200=bool(f['s200'][i] and f['c'][i] > f['s200'][i]),
                                            rsi2=round(f['r2'][i], 1) if f['r2'][i] is not None else None,
                                            iv_rich=bool(f['vix'][i] and f['rv20'][i] and f['vix'][i] * 0.9 > f['rv20'][i] * 1.10))
        for r in st['strategies']:
            if not r['approved']: continue
            s = G.get(r['name'])
            if not s or not entry_ok(s['rule'], f, i): continue
            S = (opts.get(t) or {}).get('spot') or f['c'][i]
            sw = ((opts.get(t) or {}).get('expiries') or {}).get('swing' if s['dte'] >= 21 else 'near') or {}
            atm = (sw.get('atm_iv') or 0) / 100 or 0.9 * f['vix'][i]
            legs = make(s['kind'], S, s['dte'] / 365, atm, s['p'], True)
            out['ideas'].append(dict(ticker=t, strategy=r['name'], side=r['side'], dte=s['dte'],
                                     legs=[dict(strike=round(L.K), type='call' if L.call else 'put', action='buy' if L.qty > 0 else 'sell') for L in legs],
                                     iv_used=round(atm * 100, 1), oos=r['spy_oos'], note='indicative strikes from the delta target; price from the live chain'))
    json.dump(out, open(os.path.join(DATA, 'book_b_live.json'), 'w'), indent=1)
    print(json.dumps(out, indent=1)[:3000])


if __name__ == '__main__':
    {'backtest': backtest, 'live': live}[sys.argv[1] if len(sys.argv) > 1 else 'backtest']()
