"""Smart-money-concepts engine for the Market Desk (daily bars, no lookahead).

Definitions (kept identical to the Desk SMC TradingView indicator):
  swing high/low   pivot with LEN bars on each side; only known LEN bars after it forms
  BOS / CHoCH      a close beyond the last confirmed swing high (bullish) or low (bearish);
                   BOS when it continues the current structure, CHoCH when it flips it
  FVG              bullish: low[i] > high[i-2]; bearish: high[i] < low[i-2]; ignored if smaller than MIN_FVG x ATR14
                   touched when price trades into it, half-filled at its midpoint (CE), filled when it trades through
  order block      on a bullish break, the last down-close candle at or before the lowest low of the leg that broke
                   structure (bearish mirror); zone = that candle's low..high; dead once a close goes beyond it
  liquidity        buy-side = untaken swing highs (equal highs when two sit within EQ x ATR), sell-side = untaken swing lows
                   sweep = trades beyond the level but closes back inside; taken = closes beyond it
  dealing range    last confirmed swing high and low; premium above the 50% line, discount below
  volume nodes     volume-at-price over the last VP_BARS bars: POC, high-volume nodes, low-volume gaps

python3 scripts/smc.py levels <TICKER> [...]   -> current zones and next-draw estimate as JSON
python3 scripts/smc.py backtest                 -> data/smc_stats.json (all tickers in data/)
"""
import csv, json, math, os, random, sys
from statistics import median

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
LEN, MIN_FVG, EQ, VP_BARS, VP_BINS = 5, 0.25, 0.10, 120, 40
INDEX = {'SPY', 'QQQ', 'IWM', 'DIA'}


def load(t):
    rows = list(csv.DictReader(open(os.path.join(ROOT, 'data', f'{t}.csv'))))
    D = [r['date'] for r in rows]
    O, H, L, C, V = ([float(r[k] or 0) for r in rows] for k in ('open', 'high', 'low', 'close', 'volume'))
    return D, O, H, L, C, V


def atr(H, L, C, n=14):
    out, a = [], None
    for i in range(len(C)):
        tr = H[i] - L[i] if i == 0 else max(H[i] - L[i], abs(H[i] - C[i - 1]), abs(L[i] - C[i - 1]))
        a = tr if a is None else a + (tr - a) / n
        out.append(a)
    return out


def scan(D, O, H, L, C, V):
    """Walk forward bar by bar; returns events and the state at the last bar."""
    n = len(C); A = atr(H, L, C)
    swings_h, swings_l = [], []          # (idx, price, taken_flag, swept_flag)
    last_h = last_l = None               # last confirmed swing (idx, price)
    trend = 0                            # +1 bullish structure, -1 bearish
    fvgs, obs, events = [], [], []
    sma = []; run = 0.0
    for k in range(n):
        run += C[k] - (C[k - 200] if k >= 200 else 0)
        sma.append(run / 200 if k >= 199 else None)
    def ctx(i):
        hi = swings_h[-1]['px'] if swings_h else None; lo = swings_l[-1]['px'] if swings_l else None
        eqm = (hi + lo) / 2 if hi and lo else None
        return dict(trend=trend, above200=(sma[i] is not None and C[i] > sma[i]), eq=eqm)
    for i in range(n):
        # confirm pivots LEN bars late
        p = i - LEN
        if p >= LEN:
            if H[p] == max(H[p - LEN:i + 1]) and H[p] > max(H[p - LEN:p] + H[p + 1:i + 1] or [-1]):
                last_h = (p, H[p]); swings_h.append({'i': p, 'px': H[p], 'state': 'open', 'conf': i})
            if L[p] == min(L[p - LEN:i + 1]) and L[p] < min(L[p - LEN:p] + L[p + 1:i + 1] or [1e18]):
                last_l = (p, L[p]); swings_l.append({'i': p, 'px': L[p], 'state': 'open', 'conf': i})
        # liquidity: sweeps and takes
        for s in swings_h:
            if s['state'] == 'open' and i > s['conf']:
                if C[i] > s['px']:
                    s['state'] = 'taken'; s['when'] = i
                elif H[i] > s['px']:
                    s['state'] = 'swept'; s['when'] = i; events.append(('sweep_high', i, s['px']))
        for s in swings_l:
            if s['state'] == 'open' and i > s['conf']:
                if C[i] < s['px']:
                    s['state'] = 'taken'; s['when'] = i
                elif L[i] < s['px']:
                    s['state'] = 'swept'; s['when'] = i; events.append(('sweep_low', i, s['px']))
        # structure breaks
        if last_h and C[i] > last_h[1] and (i == 0 or C[i - 1] <= last_h[1]):
            kind = 'BOS' if trend == 1 else 'CHoCH'
            lo_i = min(range(last_l[0] if last_l else max(0, i - 20), i + 1), key=lambda k: L[k])
            ob_i = next((k for k in range(lo_i, max(lo_i - 10, -1), -1) if C[k] < O[k]), lo_i)
            obs.append({'dir': 1, 'i': ob_i, 'made': i, 'top': H[ob_i], 'bot': L[ob_i], 'state': 'fresh', 'kind': kind, **ctx(i)})
            events.append((f'{kind}_up', i, last_h[1])); trend = 1; last_h = None
        if last_l and C[i] < last_l[1] and (i == 0 or C[i - 1] >= last_l[1]):
            kind = 'BOS' if trend == -1 else 'CHoCH'
            hi_i = max(range(last_h[0] if last_h else max(0, i - 20), i + 1), key=lambda k: H[k])
            ob_i = next((k for k in range(hi_i, max(hi_i - 10, -1), -1) if C[k] > O[k]), hi_i)
            obs.append({'dir': -1, 'i': ob_i, 'made': i, 'top': H[ob_i], 'bot': L[ob_i], 'state': 'fresh', 'kind': kind, **ctx(i)})
            events.append((f'{kind}_dn', i, last_l[1])); trend = -1; last_l = None
        # FVGs
        if i >= 2:
            if L[i] > H[i - 2] and L[i] - H[i - 2] >= MIN_FVG * A[i]:
                fvgs.append({'dir': 1, 'i': i, 'top': L[i], 'bot': H[i - 2], 'state': 'open', **ctx(i)})
            if H[i] < L[i - 2] and L[i - 2] - H[i] >= MIN_FVG * A[i]:
                fvgs.append({'dir': -1, 'i': i, 'top': L[i - 2], 'bot': H[i], 'state': 'open', **ctx(i)})
        for g in fvgs:
            if g['state'] in ('filled',) or i <= g['i']:
                continue
            mid = (g['top'] + g['bot']) / 2
            if g['dir'] == 1:
                if L[i] <= g['bot']: g['state'] = 'filled'; g.setdefault('touch', i); g.setdefault('ce', i); g['fill'] = i
                elif L[i] <= mid: g['state'] = 'half'; g.setdefault('touch', i); g.setdefault('ce', i)
                elif L[i] <= g['top'] and g['state'] == 'open': g['state'] = 'touched'; g['touch'] = i
            else:
                if H[i] >= g['top']: g['state'] = 'filled'; g.setdefault('touch', i); g.setdefault('ce', i); g['fill'] = i
                elif H[i] >= mid: g['state'] = 'half'; g.setdefault('touch', i); g.setdefault('ce', i)
                elif H[i] >= g['bot'] and g['state'] == 'open': g['state'] = 'touched'; g['touch'] = i
        for b in obs:
            if b['state'] == 'dead' or i <= b['made']:
                continue
            if (b['dir'] == 1 and C[i] < b['bot']) or (b['dir'] == -1 and C[i] > b['top']):
                b['state'] = 'dead'; b['dead'] = i
            elif (b['dir'] == 1 and L[i] <= b['top']) or (b['dir'] == -1 and H[i] >= b['bot']):
                if b['state'] == 'fresh': b['state'] = 'tested'; b['test'] = i
    return dict(A=A, sma=sma, trend=trend, swings_h=swings_h, swings_l=swings_l, fvgs=fvgs, obs=obs, events=events)


def volume_nodes(H, L, C, V, bars=VP_BARS, bins=VP_BINS):
    h, l, c, v = H[-bars:], L[-bars:], C[-bars:], V[-bars:]
    lo, hi = min(l), max(h); step = (hi - lo) / bins or 1
    vol = [0.0] * bins
    for a, b, x in zip(l, h, v):
        i0, i1 = int((a - lo) / step), min(bins - 1, int((b - lo) / step))
        for k in range(i0, i1 + 1):
            vol[k] += x / (i1 - i0 + 1)
    px = [lo + (k + 0.5) * step for k in range(bins)]
    poc = max(range(bins), key=lambda k: vol[k]); mean = sum(vol) / bins
    hvn = [round(px[k], 2) for k in range(1, bins - 1) if vol[k] > vol[k - 1] and vol[k] >= vol[k + 1] and vol[k] > 1.2 * mean]
    lvn = [round(px[k], 2) for k in range(1, bins - 1) if vol[k] < vol[k - 1] and vol[k] <= vol[k + 1] and vol[k] < 0.6 * mean]
    # value area 70%
    order = sorted(range(bins), key=lambda k: -vol[k]); tot = 0; va = []
    for k in order:
        va.append(k); tot += vol[k]
        if tot >= 0.7 * sum(vol): break
    return dict(poc=round(px[poc], 2), vah=round(px[max(va)] + step / 2, 2), val=round(px[min(va)] - step / 2, 2), hvn=hvn, lvn=lvn)


def levels(t, stats=None):
    D, O, H, L, C, V = load(t)
    s = scan(D, O, H, L, C, V); n = len(C) - 1; px = C[-1]; A = s['A'][-1]
    r2 = lambda x: None if x is None else round(x, 2)
    recent = lambda x: n - x['i'] <= 250
    open_h = [x for x in s['swings_h'] if x['state'] == 'open' and x['px'] > px and recent(x)]
    open_l = [x for x in s['swings_l'] if x['state'] == 'open' and x['px'] < px and recent(x)]
    bsl = sorted(open_h, key=lambda x: x['px'])[:4]
    ssl = sorted(open_l, key=lambda x: -x['px'])[:4]

    def eq(pool):
        out = []
        for a in pool:
            same = [b for b in pool if b is not a and abs(b['px'] - a['px']) <= EQ * A]
            if same: out.append(round(a['px'], 2))
        return sorted(set(out))
    allh = [x for x in s['swings_h'] if x['state'] == 'open' and recent(x)]; alll = [x for x in s['swings_l'] if x['state'] == 'open' and recent(x)]
    fv = [g for g in s['fvgs'] if g['state'] != 'filled' and n - g['i'] <= 250]
    bull_fvg = sorted([g for g in fv if g['dir'] == 1 and g['top'] < px * 1.001], key=lambda g: -g['top'])[:4]
    bear_fvg = sorted([g for g in fv if g['dir'] == -1 and g['bot'] > px * 0.999], key=lambda g: g['bot'])[:4]
    seen, ob = set(), []
    for b in s['obs']:
        if b['state'] != 'dead' and n - b['made'] <= 250 and (b['i'], b['dir']) not in seen:
            seen.add((b['i'], b['dir'])); ob.append(b)
    bull_ob = sorted([b for b in ob if b['dir'] == 1 and b['top'] < px * 1.001], key=lambda b: -b['top'])[:3]
    bear_ob = sorted([b for b in ob if b['dir'] == -1 and b['bot'] > px * 0.999], key=lambda b: b['bot'])[:3]
    hs = [x for x in s['swings_h']]; ls = [x for x in s['swings_l']]
    # dealing range = the current leg: last swing high and the lowest low since it (bearish), or last swing low and the highest high since it (bullish)
    if s['trend'] == 1 and ls:
        k0 = ls[-1]['i']; rng_lo = ls[-1]['px']; rng_hi = max(H[k0:])
    elif hs:
        k0 = hs[-1]['i']; rng_hi = hs[-1]['px']; rng_lo = min(L[k0:])
    else:
        rng_hi, rng_lo = max(H[-60:]), min(L[-60:])
    eqm = (rng_hi + rng_lo) / 2
    zone = 'premium' if px > eqm else 'discount'
    last_ev = [e for e in s['events'] if e[0].startswith(('BOS', 'CHoCH'))][-3:]
    vp = volume_nodes(H, L, C, V)
    trend = 'bullish' if s['trend'] == 1 else 'bearish' if s['trend'] == -1 else 'none'
    fz = lambda g: dict(top=r2(g['top']), bot=r2(g['bot']), ce=r2((g['top'] + g['bot']) / 2), date=D[g.get('i', g.get('made'))], state=g['state'])
    # next draw estimate
    if s['trend'] == 1:
        draw = bsl[0]['px'] if bsl else None
        demand = [*(fz(g) | {'type': 'FVG'} for g in bull_fvg[:2]), *(fz(b) | {'type': 'OB'} for b in bull_ob[:2])]
        demand = sorted(demand, key=lambda z: -z['top'])
        protected = ls[-1]['px'] if ls else None
        plan = 'Bullish structure: the market tends to reach for buy-side liquidity above; pullbacks into demand below are where buyers have defended.'
    elif s['trend'] == -1:
        draw = ssl[0]['px'] if ssl else None
        demand = [*(fz(g) | {'type': 'FVG'} for g in bear_fvg[:2]), *(fz(b) | {'type': 'OB'} for b in bear_ob[:2])]
        demand = sorted(demand, key=lambda z: z['bot'])
        protected = hs[-1]['px'] if hs else None
        plan = 'Bearish structure: the market tends to reach for sell-side liquidity below; rallies into supply above are where sellers have defended.'
    else:
        draw, demand, protected, plan = None, [], None, 'No structure yet.'
    if draw is None and s['trend'] == -1: draw = rng_lo
    if draw is None and s['trend'] == 1: draw = rng_hi
    # internal structure (2-bar pivots): the nearest level whose close would flip short-term structure
    def last_pivot(arr, hi, k=2):
        for j in range(len(arr) - 1 - k, k - 1, -1):
            w = arr[j - k:j + k + 1]
            if (hi and arr[j] == max(w)) or (not hi and arr[j] == min(w)):
                return arr[j], D[j]
        return None, None
    ih, ihd = last_pivot(H, True); il, ild = last_pivot(L, False)
    internal = dict(flip_up=r2(ih) if ih and ih > px else None, flip_up_date=ihd, flip_down=r2(il) if il and il < px else None, flip_down_date=ild)
    support = sorted([*(fz(g) | {'type': 'FVG'} for g in bull_fvg[:2]), *(fz(b) | {'type': 'OB'} for b in bull_ob[:2])], key=lambda z: -z['top'])[:3]
    supply = sorted([*(fz(g) | {'type': 'FVG'} for g in bear_fvg[:2]), *(fz(b) | {'type': 'OB'} for b in bear_ob[:2])], key=lambda z: z['bot'])[:3]
    out = dict(ticker=t, date=D[-1], close=r2(px), atr=r2(A), trend=trend,
               last_breaks=[dict(kind=e[0], date=D[e[1]], level=r2(e[2])) for e in last_ev],
               dealing_range=dict(high=r2(rng_hi), low=r2(rng_lo), eq=r2(eqm), zone=zone),
               buy_side=[r2(x['px']) for x in bsl], sell_side=[r2(x['px']) for x in ssl],
               equal_highs=eq(allh)[-3:], equal_lows=eq(alll)[:3],
               bull_fvg=[fz(g) for g in bull_fvg], bear_fvg=[fz(g) for g in bear_fvg],
               bull_ob=[fz(b) for b in bull_ob], bear_ob=[fz(b) for b in bear_ob], volume=vp,
               support_zones=support, supply_zones=supply, internal=internal,
               next=dict(draw=r2(draw), zones=demand[:3], invalidation=r2(protected), note=plan))
    if stats:
        k = 'index' if t in INDEX else 'stock'
        st = stats.get(k, {})
        out['odds'] = dict(draw_reached=st.get('draw', {}).get('bull' if s['trend'] == 1 else 'bear'),
                           fvg=st.get('fvg'), ob=st.get('ob'), sweep=st.get('sweep'))
    return out


# ---------------- backtest ----------------
def first_hit(H, L, i, up, dn, horizon):
    """From bar i+1, which comes first: high >= up or low <= dn. Returns ('up'|'dn'|None, bars)."""
    for k in range(i + 1, min(len(H), i + 1 + horizon)):
        a, b = H[k] >= up, L[k] <= dn
        if a and b: return 'both', k - i
        if a: return 'up', k - i
        if b: return 'dn', k - i
    return None, None


def backtest(tickers):
    rnd = random.Random(7)
    agg = {g: dict(fvg=dict(n=0, touch20=0, ce20=0, fill20=0, fill60=0, days_touch=[]),
                   fvg_trade=dict(n=0, win=0, base_n=0, base_win=0),
                   ob=dict(n=0, win=0, base_n=0, base_win=0),
                   sweep=dict(n=0, win=0, base_n=0, base_win=0),
                   draw=dict(bull_n=0, bull_hit=0, bear_n=0, bear_hit=0, days=[], bull_exp=0.0, bear_exp=0.0),
                   var={k: dict(n=0, win=0, base_n=0, base_win=0) for k in ('fvg_with_trend', 'fvg_trend_200', 'fvg_discount', 'ob_choch', 'ob_with_trend_200', 'ict_model', 'ict_long', 'ict_short', 'ict_long_above200', 'ict_long_pre2015', 'ict_long_2015on')},
                   brk=dict(choch_up=[], choch_dn=[], bos_up=[], bos_dn=[], drift=[])) for g in ('index', 'stock')}
    per = {}
    for t in tickers:
        try:
            D, O, H, L, C, V = load(t)
        except Exception:
            continue
        if len(C) < 400: continue
        g = 'index' if t in INDEX else 'stock'
        s = scan(D, O, H, L, C, V); A = s['A']; n = len(C)
        a = agg[g]; pt = dict(n=0, fill20=0)

        def baseline(side, risk_atr, horizon=30, R=2.0, tries=2):
            for _ in range(tries):
                j = rnd.randrange(60, n - horizon - 1)
                r = risk_atr * A[j]
                if r <= 0: continue
                up, dn = (C[j] + R * r, C[j] - r) if side == 1 else (C[j] + r, C[j] - R * r)
                res, _ = first_hit(H, L, j, up, dn, horizon)
                key = 'up' if side == 1 else 'dn'
                yield res == key
        # FVG fill / reaction
        for f in s['fvgs']:
            i = f['i']
            if i < 60 or i > n - 61: continue
            a['fvg']['n'] += 1; pt['n'] += 1
            t20 = f.get('touch'); c20 = f.get('ce'); f20 = f.get('fill')
            if t20 and t20 - i <= 20: a['fvg']['touch20'] += 1; a['fvg']['days_touch'].append(t20 - i)
            if c20 and c20 - i <= 20: a['fvg']['ce20'] += 1
            if f20 and f20 - i <= 20: a['fvg']['fill20'] += 1; pt['fill20'] += 1
            if f20 and f20 - i <= 60: a['fvg']['fill60'] += 1
            # trade from first touch: entry at gap edge, stop beyond far edge + 0.1 ATR, target 2R
            if t20 and t20 - i <= 60 and t20 < n - 31:
                k = t20; e = f['top'] if f['dir'] == 1 else f['bot']
                stop = f['bot'] - 0.1 * A[i] if f['dir'] == 1 else f['top'] + 0.1 * A[i]
                r = abs(e - stop)
                if r > 0:
                    up, dn = (e + 2 * r, stop) if f['dir'] == 1 else (stop, e - 2 * r)
                    res, _ = first_hit(H, L, k, up, dn, 30)
                    # bar k itself traded into the gap; if it also closed beyond the stop, it's a loss
                    if (f['dir'] == 1 and L[k] <= stop) or (f['dir'] == -1 and H[k] >= stop): res = 'dn' if f['dir'] == 1 else 'up'
                    won = res == ('up' if f['dir'] == 1 else 'dn')
                    a['fvg_trade']['n'] += 1; a['fvg_trade']['win'] += won
                    bl = list(baseline(f['dir'], r / A[i]))
                    for w in bl:
                        a['fvg_trade']['base_n'] += 1; a['fvg_trade']['base_win'] += w
                    tags = []
                    if f['trend'] == f['dir']: tags.append('fvg_with_trend')
                    if f['trend'] == f['dir'] and f['above200'] == (f['dir'] == 1): tags.append('fvg_trend_200')
                    if f['eq'] and ((f['dir'] == 1 and f['top'] < f['eq']) or (f['dir'] == -1 and f['bot'] > f['eq'])): tags.append('fvg_discount')
                    for tg in tags:
                        v = a['var'][tg]; v['n'] += 1; v['win'] += won; v['base_n'] += len(bl); v['base_win'] += sum(bl)
        # order block retest
        for b in s['obs']:
            k = b.get('test')
            if not k or k < 60 or k > n - 31: continue
            e = b['top'] if b['dir'] == 1 else b['bot']
            stop = b['bot'] - 0.1 * A[k] if b['dir'] == 1 else b['top'] + 0.1 * A[k]
            r = abs(e - stop)
            if r <= 0: continue
            up, dn = (e + 2 * r, stop) if b['dir'] == 1 else (stop, e - 2 * r)
            res, _ = first_hit(H, L, k, up, dn, 30)
            if (b['dir'] == 1 and L[k] <= stop) or (b['dir'] == -1 and H[k] >= stop): res = 'dn' if b['dir'] == 1 else 'up'
            won = res == ('up' if b['dir'] == 1 else 'dn')
            a['ob']['n'] += 1; a['ob']['win'] += won
            bl = list(baseline(b['dir'], r / A[k]))
            for w in bl:
                a['ob']['base_n'] += 1; a['ob']['base_win'] += w
            tags = []
            if b['kind'] == 'CHoCH': tags.append('ob_choch')
            if b['kind'] == 'BOS' and b['above200'] == (b['dir'] == 1): tags.append('ob_with_trend_200')
            for tg in tags:
                v = a['var'][tg]; v['n'] += 1; v['win'] += won; v['base_n'] += len(bl); v['base_win'] += sum(bl)
        # sweeps: wick beyond a swing and close back inside -> fade it; stop beyond the sweep extreme, 2R
        for ev, i, lvl in s['events']:
            if not ev.startswith('sweep') or i < 60 or i > n - 31: continue
            side = 1 if ev == 'sweep_low' else -1
            stop = L[i] - 0.1 * A[i] if side == 1 else H[i] + 0.1 * A[i]
            r = abs(C[i] - stop)
            if r <= 0: continue
            up, dn = (C[i] + 2 * r, stop) if side == 1 else (stop, C[i] - 2 * r)
            res, _ = first_hit(H, L, i, up, dn, 30)
            a['sweep']['n'] += 1; a['sweep']['win'] += res == ('up' if side == 1 else 'dn')
            for w in baseline(side, r / A[i]):
                a['sweep']['base_n'] += 1; a['sweep']['base_win'] += w
        # draw on liquidity: at each structure break, is the nearest opposing pool reached before the protected swing breaks?
        brk = [e for e in s['events'] if e[0].startswith(('BOS', 'CHoCH'))]
        for ev, i, lvl in brk:
            if i < 60 or i > n - 61: continue
            if ev.endswith('_up'):
                pool = [x['px'] for x in s['swings_h'] if x['conf'] <= i and x['px'] > C[i] and x.get('when', 10**9) > i]
                prot = [x['px'] for x in s['swings_l'] if x['conf'] <= i]
                if not pool or not prot: continue
                up_l, dn_l = min(pool), prot[-1]
                if dn_l >= C[i]: continue
                res, d = first_hit(H, L, i, up_l, dn_l, 60)
                a['draw']['bull_n'] += 1; a['draw']['bull_hit'] += res == 'up'
                a['draw']['bull_exp'] += (C[i] - dn_l) / (up_l - dn_l)
                if res == 'up': a['draw']['days'].append(d)
            else:
                pool = [x['px'] for x in s['swings_l'] if x['conf'] <= i and x['px'] < C[i] and x.get('when', 10**9) > i]
                prot = [x['px'] for x in s['swings_h'] if x['conf'] <= i]
                if not pool or not prot: continue
                up_l, dn_l = prot[-1], max(pool)
                if up_l <= C[i]: continue
                res, d = first_hit(H, L, i, up_l, dn_l, 60)
                a['draw']['bear_n'] += 1; a['draw']['bear_hit'] += res == 'dn'
                a['draw']['bear_exp'] += (up_l - C[i]) / (up_l - dn_l)
                if res == 'dn': a['draw']['days'].append(d)
            k = ev.lower().replace('choch', 'choch')
            if i + 20 < n:
                a['brk'][('choch' if ev.startswith('CHoCH') else 'bos') + ('_up' if ev.endswith('_up') else '_dn')].append(100 * (C[i + 20] / C[i] - 1))
        sweeps = [(ev, i) for ev, i, _ in s['events'] if ev.startswith('sweep')]
        chochs = [(ev, i) for ev, i, _ in s['events'] if ev.startswith('CHoCH')]
        for ev, i in sweeps:
            side = 1 if ev == 'sweep_low' else -1
            ch = next((j for e2, j in chochs if i < j <= i + 10 and e2.endswith('_up' if side == 1 else '_dn')), None)
            if not ch: continue
            gap = next((f for f in s['fvgs'] if f['dir'] == side and i <= f['i'] <= ch + 3), None)
            if not gap or not gap.get('touch') or gap['touch'] - gap['i'] > 20 or gap['touch'] > n - 31: continue
            k = gap['touch']; e = gap['top'] if side == 1 else gap['bot']
            stop = (L[i] - 0.1 * A[i]) if side == 1 else (H[i] + 0.1 * A[i])
            r = abs(e - stop)
            if r <= 0 or (side == 1 and stop >= e) or (side == -1 and stop <= e): continue
            up, dn = (e + 2 * r, stop) if side == 1 else (stop, e - 2 * r)
            res, _ = first_hit(H, L, k, up, dn, 30)
            if (side == 1 and L[k] <= stop) or (side == -1 and H[k] >= stop): res = 'dn' if side == 1 else 'up'
            won = res == ('up' if side == 1 else 'dn'); bl = list(baseline(side, r / A[k]))
            tags = ['ict_model', 'ict_long' if side == 1 else 'ict_short']
            if side == 1 and s['sma'][i] is not None and C[i] > s['sma'][i]: tags.append('ict_long_above200')
            if side == 1: tags.append('ict_long_2015on' if D[i] >= '2015' else 'ict_long_pre2015')
            for tg in tags:
                v = a['var'][tg]; v['n'] += 1; v['win'] += won; v['base_n'] += len(bl); v['base_win'] += sum(bl)
        for j in range(60, n - 20, 5):
            a['brk']['drift'].append(100 * (C[j + 20] / C[j] - 1))
        per[t] = dict(fvg_fill20=round(100 * pt['fill20'] / pt['n'], 1) if pt['n'] else None, n=pt['n'])
    pc = lambda x, y: round(100 * x / y, 1) if y else None
    mean = lambda v: round(sum(v) / len(v), 2) if v else None
    out = {}
    for g, a in agg.items():
        f = a['fvg']
        out[g] = dict(
            fvg=dict(n=f['n'], touch20=pc(f['touch20'], f['n']), ce20=pc(f['ce20'], f['n']), fill20=pc(f['fill20'], f['n']), fill60=pc(f['fill60'], f['n']),
                     median_days_to_touch=median(f['days_touch']) if f['days_touch'] else None,
                     trade_2R_win=pc(a['fvg_trade']['win'], a['fvg_trade']['n']), trade_n=a['fvg_trade']['n'],
                     random_2R_win=pc(a['fvg_trade']['base_win'], a['fvg_trade']['base_n'])),
            ob=dict(n=a['ob']['n'], hold_2R=pc(a['ob']['win'], a['ob']['n']), random_2R=pc(a['ob']['base_win'], a['ob']['base_n'])),
            sweep=dict(n=a['sweep']['n'], reversal_2R=pc(a['sweep']['win'], a['sweep']['n']), random_2R=pc(a['sweep']['base_win'], a['sweep']['base_n'])),
            variants={k: dict(n=v['n'], win_2R=pc(v['win'], v['n']), random_2R=pc(v['base_win'], v['base_n'])) for k, v in a['var'].items()},
            draw=dict(bull=pc(a['draw']['bull_hit'], a['draw']['bull_n']), bull_distance_odds=pc(a['draw']['bull_exp'], a['draw']['bull_n']),
                      bear_distance_odds=pc(a['draw']['bear_exp'], a['draw']['bear_n']), bull_n=a['draw']['bull_n'], bear=pc(a['draw']['bear_hit'], a['draw']['bear_n']),
                      bear_n=a['draw']['bear_n'], median_days=median(a['draw']['days']) if a['draw']['days'] else None),
            breaks={k: dict(n=len(v), avg20=mean(v)) for k, v in a['brk'].items()})
    out['per_ticker'] = per
    out['notes'] = ('Daily bars, 1999 onward where available. 2R trades: entry at the zone edge on first touch, stop just beyond the zone, '
                    'target twice the risk, 30-day limit; a random 2R trade with the same stop size from random days is the baseline '
                    '(with 2R targets, a coin flip wins about a third of the time).')
    return out


if __name__ == '__main__':
    cmd = sys.argv[1] if len(sys.argv) > 1 else 'backtest'
    if cmd == 'backtest':
        ts = sorted(f[:-4] for f in os.listdir(os.path.join(ROOT, 'data')) if f.endswith('.csv') and f[:-4].isupper())
        st = backtest(ts)
        json.dump(st, open(os.path.join(ROOT, 'data', 'smc_stats.json'), 'w'), indent=1)
        print(json.dumps({k: v for k, v in st.items() if k != 'per_ticker'}, indent=1))
    else:
        sp = os.path.join(ROOT, 'data', 'smc_stats.json')
        stats = json.load(open(sp)) if os.path.exists(sp) else None
        print(json.dumps({t: levels(t, stats) for t in sys.argv[2:]}, indent=1))
