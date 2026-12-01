"""Which option structure works best with the desk's validated swing setups?

Replays every validated setup trade (same entries/exits as the stock backtest) on daily data and prices
option structures with Black-Scholes at entry and exit. There is no free history of real option prices,
so implied volatility is modeled as 20-day realized volatility x 1.15 (implied usually trades above
realized), with no skew. Each option round trip pays a 3% half-spread on each side.
Treat results as a comparison between structures, not as exact P&L.

python3 scripts/options_sim.py  -> data/options_sim.json
"""
import json, math, os, sys
import numpy as np, pandas as pd
sys.path.insert(0, '/home/claude/bt')
from engine import features, setups, run  # noqa: E402

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
R, SPREAD, IVX = 0.04, 0.03, 1.15
ETF = {'SPY', 'QQQ', 'IWM', 'DIA', 'XLK', 'XLC', 'XLY', 'XLF', 'XLV', 'XLI', 'XLE', 'XLP', 'XLU', 'XLB', 'XLRE'}
QUAL = {'RSI2 pullback (long)': 'all', '3-day selloff in uptrend (long)': 'all', 'Capitulation bounce below 200 (long)': 'all',
        '55-day high breakout (long)': 'stocks', '20-day breakout after squeeze (long)': 'stocks', 'RSI2 overbought in downtrend (short)': 'etf'}


def N(x): return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def bs(S, K, T, v, call):
    if T <= 0: return max(0.0, (S - K) if call else (K - S))
    v = max(v, 0.05); d1 = (math.log(S / K) + (R + v * v / 2) * T) / (v * math.sqrt(T)); d2 = d1 - v * math.sqrt(T)
    return S * N(d1) - K * math.exp(-R * T) * N(d2) if call else K * math.exp(-R * T) * N(-d2) - S * N(-d1)


def strike_for_delta(S, T, v, delta, call):
    # solve d1 for target |delta| and back out K
    from statistics import NormalDist
    z = NormalDist().inv_cdf(delta if call else 1 - delta)
    return S * math.exp(-(z * v * math.sqrt(T)) + (R + v * v / 2) * T)


STRUCTS = {  # name: (dte, delta, spread_target)
    'Long 0.70Δ, 45 DTE': (45, 0.70, None),
    'Long 0.50Δ (ATM), 45 DTE': (45, 0.50, None),
    'Long 0.30Δ (OTM), 45 DTE': (45, 0.30, None),
    'Long ATM, 14 DTE': (14, 0.50, None),
    'Long ATM, 30 DTE': (30, 0.50, None),
    'Long 0.60Δ, 30 DTE': (30, 0.60, None),
    'Long ATM, 90 DTE': (90, 0.50, None),
    'Debit spread 0.60Δ / +2 ATR, 45 DTE': (45, 0.60, 2.0),
}


def sim():
    rows = []
    for fn in sorted(os.listdir(os.path.join(ROOT, 'data'))):
        if not fn.endswith('.csv') or not fn[:-4].isupper(): continue
        t = fn[:-4]
        try:
            df = pd.read_csv(os.path.join(ROOT, 'data', fn), parse_dates=['date']).set_index('date')
        except Exception:
            continue
        if len(df) < 400: continue
        c = df['close']; f = features(c)
        hv = np.log(c).diff().rolling(20).std() * math.sqrt(252)
        hv_rank = hv.rolling(252).rank(pct=True)
        for name, rule in setups(f).items():
            q = QUAL.get(name)
            if not q or (q == 'stocks' and t in ETF) or (q == 'etf' and t not in ETF): continue
            tr = run(f, rule)
            for _, x in tr.iterrows():
                i, j = c.index.get_loc(x.entry), c.index.get_loc(x.exit)
                S0, S1 = c.iloc[i], c.iloc[j]; v0, v1 = hv.iloc[i], hv.iloc[j]
                if not (v0 > 0 and v1 > 0): continue
                iv0, iv1 = max(0.12, v0 * IVX), max(0.12, v1 * IVX)
                call = rule['side'] == 1; days = (x.exit - x.entry).days
                out = dict(t=t, setup=name, year=x.entry.year, stock=100 * x.ret, ivr=hv_rank.iloc[i], iv=iv0, days=days)
                for sn, (dte, dl, sp) in STRUCTS.items():
                    T0 = dte / 365
                    if days > dte:  # option expires before the stock exit: settle at the expiry-day close
                        jx = min(c.index.searchsorted(x.entry + pd.Timedelta(days=dte), side='right') - 1, len(c) - 1)
                        Sx, Tx, ivx = c.iloc[jx], 0.0, iv1
                    else:
                        Sx, Tx, ivx = S1, (dte - days) / 365, iv1
                    K = strike_for_delta(S0, T0, iv0, dl, call)
                    p0 = bs(S0, K, T0, iv0, call); p1 = bs(Sx, K, Tx, ivx, call)
                    if sp:
                        atr = f.atr.iloc[i]; K2 = S0 + (1 if call else -1) * sp * atr
                        p0 -= bs(S0, K2, T0, iv0, call); p1 -= bs(Sx, K2, Tx, ivx, call)
                    cost = p0 * (1 + SPREAD); proceeds = max(0.0, p1 * (1 - SPREAD))
                    out[sn] = 100 * (proceeds / cost - 1) if cost > 0 else np.nan
                rows.append(out)
    return pd.DataFrame(rows)


def summarize(d, col):
    x = d[col].dropna()
    if not len(x): return None
    w = x[x > 0]; l = x[x <= 0]
    return dict(n=int(len(x)), win=round(100 * len(w) / len(x), 1), avg=round(x.mean(), 1), median=round(x.median(), 1),
                pf=round(w.sum() / -l.sum(), 2) if l.sum() < 0 else None, worst10=round(x.quantile(0.1), 1))


if __name__ == '__main__':
    d = sim()
    cols = ['stock'] + list(STRUCTS)
    res = dict(notes=__doc__.strip().split('\n\n')[1], n_trades=len(d))
    res['all'] = {k: summarize(d, k) for k in cols}
    res['by_iv'] = {}
    for lab, m in (('low IV (bottom 30% of its year)', d.ivr < 0.3), ('mid IV', (d.ivr >= 0.3) & (d.ivr <= 0.7)), ('high IV (top 30%)', d.ivr > 0.7)):
        res['by_iv'][lab] = {k: summarize(d[m], k) for k in cols}
    res['by_setup'] = {s: {k: summarize(g, k) for k in cols} for s, g in d.groupby('setup')}
    res['recent_2015on'] = {k: summarize(d[d.year >= 2015], k) for k in cols}
    json.dump(res, open(os.path.join(ROOT, 'data', 'options_sim.json'), 'w'), indent=1)
    pd.set_option('display.width', 200)
    print('trades', len(d))
    for sec in ('all', 'recent_2015on'):
        print(sec); print(pd.DataFrame(res[sec]).T[['n', 'win', 'avg', 'median', 'pf', 'worst10']])
    for lab, v in res['by_iv'].items():
        print(lab); print(pd.DataFrame(v).T[['n', 'win', 'avg', 'pf']])
