"""Options snapshot from Tradier (needs TRADIER_TOKEN; TRADIER_BASE defaults to https://api.tradier.com/v1,
use https://sandbox.tradier.com/v1 with a sandbox token for delayed data).

For each ticker in options_watch.txt and two expirations (the first one at least 5 days out, and the one
closest to 35 days out within 21-75 days), it records:
  - spot, ATM strike, ATM implied volatility, ATM straddle mid = the options market's expected move
  - call wall (strike with the most call open interest above spot) and put wall (most put OI below spot)
  - put/call open-interest and volume ratios
  - reference contracts near 0.55 and 0.35 delta (calls and puts) with bid/ask, spread, IV, OI, breakeven
It also appends the ATM IV of the swing expiry to data/iv_history.csv once per day so IV rank can build up.
Writes data/options.json. Market data from Tradier is for the account holder only: never publish it publicly."""
import os, sys, csv, json, time, datetime as dt, urllib.request, urllib.parse, urllib.error

TOKEN = os.environ.get('TRADIER_TOKEN', '').strip()
BASE = (os.environ.get('TRADIER_BASE') or 'https://api.tradier.com/v1').rstrip('/')
if not TOKEN:
    print('TRADIER_TOKEN not set; skipping options snapshot'); sys.exit(0)

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
watch = [t.strip().upper() for t in open(os.path.join(ROOT, 'options_watch.txt')) if t.strip() and not t.startswith('#')]
calls = 0


def get(path, **q):
    global calls
    url = f'{BASE}/{path}?' + urllib.parse.urlencode(q)
    req = urllib.request.Request(url, headers={'Authorization': f'Bearer {TOKEN}', 'Accept': 'application/json'})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                calls += 1
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 429:
                time.sleep(20); continue
            raise
    raise RuntimeError('rate limited')


def as_list(x):
    return [] if x is None else x if isinstance(x, list) else [x]


def mid(o):
    b, a = o.get('bid') or 0, o.get('ask') or 0
    return round((a + b) / 2, 2) if a else (o.get('last') or None)


def contract(o, spot):
    g = o.get('greeks') or {}
    m = mid(o)
    k = o['strike']
    be = (k + m if o['option_type'] == 'call' else k - m) if m else None
    spread = round(100 * ((o.get('ask') or 0) - (o.get('bid') or 0)) / m, 1) if m else None
    return dict(symbol=o['symbol'], type=o['option_type'], strike=k, exp=o['expiration_date'], bid=o.get('bid'), ask=o.get('ask'), mid=m,
                spread_pct=spread, delta=round(g.get('delta') or 0, 2), iv=round(100 * (g.get('mid_iv') or 0), 1), oi=o.get('open_interest'),
                vol=o.get('volume'), breakeven=round(be, 2) if be else None, be_move_pct=round(100 * (be / spot - 1), 1) if be else None)


def nearest_delta(opts, kind, target):
    c = [o for o in opts if o['option_type'] == kind and (o.get('greeks') or {}).get('delta') is not None and (o.get('ask') or 0) > 0]
    return min(c, key=lambda o: abs(abs(o['greeks']['delta']) - target)) if c else None


def analyze(t):
    q = as_list(get('markets/quotes', symbols=t).get('quotes', {}).get('quote'))[0]
    spot = q.get('last') or q.get('close') or q.get('prevclose')
    exps = as_list((get('markets/options/expirations', symbol=t, includeAllRoots='true').get('expirations') or {}).get('date'))
    today = dt.date.today()
    days = [(e, (dt.date.fromisoformat(e) - today).days) for e in exps]
    near = next((e for e, d in days if d >= 5), None)
    swing_c = [(e, d) for e, d in days if 21 <= d <= 75]
    swing = min(swing_c, key=lambda x: abs(x[1] - 35))[0] if swing_c else None
    out = dict(spot=spot, quote_time=q.get('trade_date'), expiries={}, candidates=[])
    # candidate contracts for the options plan: expirations nearest 30, 45, 60 and 90 days, 0.25-0.85 delta
    cand_exps = []
    for target in (30, 45, 60, 90):
        pool = [(e, d) for e, d in days if 20 <= d <= 130]
        if pool:
            e = min(pool, key=lambda x: abs(x[1] - target))[0]
            if e not in cand_exps: cand_exps.append(e)
    chains = {}
    for e in cand_exps:
        opts = as_list((get('markets/options/chains', symbol=t, expiration=e, greeks='true').get('options') or {}).get('option'))
        opts = [o for o in opts if o.get('root_symbol', t) == t] or opts
        chains[e] = opts
        for o in opts:
            dlt = abs((o.get('greeks') or {}).get('delta') or 0)
            if 0.25 <= dlt <= 0.85 and (o.get('ask') or 0) > 0:
                out['candidates'].append(contract(o, spot) | dict(dte=(dt.date.fromisoformat(e) - today).days))
    walls_c, walls_p, gex = {}, {}, {}
    for label, e in (('near', near), ('swing', swing)):
        if not e or e in [x.get('exp') for x in out['expiries'].values()]:
            continue
        opts = chains.get(e)
        if opts is None:
            opts = as_list((get('markets/options/chains', symbol=t, expiration=e, greeks='true').get('options') or {}).get('option'))
            opts = [o for o in opts if o.get('root_symbol', t) == t] or opts
        if not opts:
            continue
        atm = min({o['strike'] for o in opts}, key=lambda k: abs(k - spot))
        ac = next((o for o in opts if o['strike'] == atm and o['option_type'] == 'call'), None)
        ap = next((o for o in opts if o['strike'] == atm and o['option_type'] == 'put'), None)
        straddle = (mid(ac) or 0) + (mid(ap) or 0) if ac and ap else None
        ivs = [(x.get('greeks') or {}).get('mid_iv') for x in (ac, ap) if x]
        ivs = [v for v in ivs if v]
        coi = sum(o.get('open_interest') or 0 for o in opts if o['option_type'] == 'call')
        poi = sum(o.get('open_interest') or 0 for o in opts if o['option_type'] == 'put')
        cv = sum(o.get('volume') or 0 for o in opts if o['option_type'] == 'call')
        pv = sum(o.get('volume') or 0 for o in opts if o['option_type'] == 'put')
        for o in opts:
            w = walls_c if o['option_type'] == 'call' else walls_p
            w[o['strike']] = w.get(o['strike'], 0) + (o.get('open_interest') or 0)
            gm = (o.get('greeks') or {}).get('gamma') or 0
            # dealer gamma exposure in $ per 1% move, using the usual convention: dealers long calls / short puts
            g = gm * (o.get('open_interest') or 0) * 100 * spot * spot * 0.01 * (1 if o['option_type'] == 'call' else -1)
            gex[o['strike']] = gex.get(o['strike'], 0) + g
        refs = {}
        for kind in ('call', 'put'):
            for tgt in (0.55, 0.35):
                o = nearest_delta(opts, kind, tgt)
                if o:
                    refs[f'{kind}_{int(tgt * 100)}d'] = contract(o, spot)
        out['expiries'][label] = dict(exp=e, dte=(dt.date.fromisoformat(e) - today).days, atm=atm,
                                      atm_iv=round(100 * sum(ivs) / len(ivs), 1) if ivs else None,
                                      exp_move=round(straddle, 2) if straddle else None,
                                      exp_move_pct=round(100 * straddle / spot, 1) if straddle else None,
                                      pc_oi=round(poi / coi, 2) if coi else None, pc_vol=round(pv / cv, 2) if cv else None, refs=refs)
    up = {k: v for k, v in walls_c.items() if k > spot}
    dn = {k: v for k, v in walls_p.items() if k < spot}
    if gex:
        ks = sorted(gex)
        king = max(ks, key=lambda k: abs(gex[k]))
        top = sorted(ks, key=lambda k: -abs(gex[k]))[:5]
        cum, flip = 0.0, None
        for a_, b_ in zip(ks, ks[1:]):
            cum += gex[a_]
            if flip is None and cum < 0 <= cum + gex[b_]:
                flip = b_
        out['gex'] = dict(king_node=king, king_sign='positive (pinning)' if gex[king] > 0 else 'negative (accelerant)',
                          nodes=[dict(strike=k, gex_musd=round(gex[k] / 1e6, 2)) for k in top],
                          total_musd=round(sum(gex.values()) / 1e6, 2), zero_gamma=flip,
                          note='from the near and swing expiries only; dealer positioning is an assumption')
    out['call_wall'] = max(up, key=up.get) if up else None
    out['put_wall'] = max(dn, key=dn.get) if dn else None
    sw = out['expiries'].get('swing') or out['expiries'].get('near') or {}
    if sw.get('exp_move'):
        out['em_hi'] = round(spot + sw['exp_move'], 2); out['em_lo'] = round(spot - sw['exp_move'], 2)
    nr = out['expiries'].get('near') or {}
    out['note'] = (f"IV {sw.get('atm_iv')}% · exp. move ±{sw.get('exp_move_pct')}% by {sw.get('exp')} · "
                   f"call wall {out['call_wall']} · put wall {out['put_wall']} · king node {(out.get('gex') or {}).get('king_node')} · P/C OI {nr.get('pc_oi')}")
    return out


res, errors = {}, {}
for t in watch:
    try:
        res[t] = analyze(t)
    except Exception as e:
        errors[t] = str(e)[:200]
    time.sleep(0.4)

now = dt.datetime.now(dt.timezone.utc)
json.dump(dict(fetched=now.strftime('%Y-%m-%dT%H:%M:%SZ'), source=BASE, calls=calls, tickers=res, errors=errors),
          open(os.path.join(ROOT, 'data', 'options.json'), 'w'), indent=0)

# IV history: one row per ticker per day (the latest run of the day wins)
hp = os.path.join(ROOT, 'data', 'iv_history.csv')
rows = list(csv.reader(open(hp))) if os.path.exists(hp) else [['date', 'ticker', 'atm_iv', 'exp_move_pct']]
d = dt.date.today().isoformat()
rows = [r for r in rows if not (r[0] == d and r[1] in res)]
for t, o in res.items():
    sw = o['expiries'].get('swing') or o['expiries'].get('near') or {}
    if sw.get('atm_iv'):
        rows.append([d, t, sw['atm_iv'], sw.get('exp_move_pct')])
csv.writer(open(hp, 'w', newline='')).writerows(rows)
print(f'{len(res)} tickers, {len(errors)} errors, {calls} API calls', errors or '')
