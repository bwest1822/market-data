"""Build data/desk.json for Braxton's private desk page (never the public dashboard).

python3 scripts/desk_private.py <tickers.json> <market.json> [--positions positions.json] [--out path]

Combines: live prices (data/premarket.json), the desk's plans (tickers.json / market.json), daily smart-money
structure (scripts/smc.py), the options plan (data/options_plan.json if present) and his positions (from the
private page's database, saved to a JSON list of {ticker, shares, cost}) into one file the page renders.
Each holding gets a plain-English situation, what it means, what to watch next and a tip: the same logic
as the Desk Pro coach panel, run on daily bars.
"""
import argparse, csv, json, os, sys, datetime as dt
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import smc  # noqa: E402

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
HOLDINGS = ["IREN", "NBIS", "NVDA", "OKLO", "GOOG", "ORCL"]
AI = {"NVDA", "AMD", "AVGO", "TSM", "MU", "SMCI", "DELL", "ANET", "VRT", "ORCL", "PLTR", "CRWV", "NBIS", "IREN", "CORZ", "APLD", "OKLO"}


def r2(x):
    return None if x is None else round(float(x), 2)


def closes(t):
    rows = list(csv.DictReader(open(os.path.join(ROOT, 'data', f'{t}.csv'))))
    return [float(r['close']) for r in rows], rows[-1]['date']


def sma(c, n):
    return sum(c[-n:]) / n if len(c) >= n else None


def situation(px, lv, plan, d):
    """Mirror of the Desk Pro coach: returns (name, tone, means, watch, tip)."""
    trend = lv['trend']; nxt = lv['next']; it = lv['internal']; dr = lv['dealing_range']
    sup = lv['supply_zones'][0] if lv['supply_zones'] else None
    dem = lv['support_zones'][0] if lv['support_zones'] else None
    atr = lv['atr'] or 1
    c = d['c']; d20, d50, d200 = sma(c, 20), sma(c, 50), sma(c, 200)
    dtrend = 'Uptrend' if px > (d200 or 0) and d50 and d50 > sma(c[:-10], 50) else 'Downtrend' if px < (d200 or 1e18) and d50 and d50 <= sma(c[:-10], 50) else 'Transition'
    stop = plan.get('stop') if plan else None; short = plan and plan.get('side') == 'short'
    trig = plan.get('trigger') if plan else None
    bull = d.get('bull_line')
    if stop and ((not short and px < stop) or (short and px > stop)):
        return ('Plan broken', 'dn', f'Price is past the plan stop ({stop}). The reason for the trade is gone.',
                'A daily close beyond the stop confirms it; a close back inside means it was only a wick.',
                'Exits are part of the plan, not a failure.')
    if trig and abs(px - trig) <= 0.6 * atr:
        return ('Breakout trigger in play', 'blue', f'Price is right at the trigger {trig}. It only counts on a daily close through it.',
                f'The last hour: is it holding beyond {trig} into the close?', 'Most fake breakouts happen intraday. Let the close decide.')
    near_wall = (sup and sup['bot'] - px <= 0.5 * atr and sup['bot'] >= px * 0.995) or (bull and bull > px and bull - px <= 0.6 * atr)
    if (trend == 'bearish' or dtrend == 'Downtrend') and near_wall:
        sup_near = sup and sup['bot'] - px <= 0.5 * atr and sup['bot'] >= px * 0.995
        w = f"supply {sup['bot']}–{sup['top']}" if sup_near else f'the bull line {bull}'
        top = sup['top'] if sup_near else bull
        return ('Bounce into a wall', 'dn', f'A downtrend stock is rallying into {w}. Bounces in downtrends usually stall here.',
                f'A daily close above {top} would break the wall; a turn back down keeps the downtrend intact.',
                'Not a place to buy. If you hold it, walls like this are where people usually trim or tighten stops.')
    if trend == 'bearish' and it.get('flip_up') is None and it.get('flip_up_date'):
        pass
    if trend == 'bearish' and it.get('flip_down') and px > (it.get('flip_up') or 1e18):
        steps = ([(d20, f'a close above the 20-day ({r2(d20)})')] if d20 and px < d20 else []) + ([(d50, f'a close above the 50-day ({r2(d50)})')] if d50 and px < d50 else []) \
            + ([(nxt.get('invalidation'), f'a CHoCH: close above {nxt.get("invalidation")}')] if nxt.get('invalidation') else [])
        todo = [x[1] for x in sorted(steps)]
        return ('Trend trying to turn', 'gold', 'Price is above the last minor high: the first sign the downtrend is ending.',
                'Next confirmations: ' + ', then '.join(todo) + '.',
                'One sign is a hint; three together are a turn.')
    if trend == 'bullish':
        prem = dr['zone'] == 'premium'
        return (('Uptrend, extended' if prem else 'Uptrend, pullback zone'), 'up',
                'Bullish structure, but price is in the upper half of the swing: buying here is chasing.' if prem else
                'Bullish structure with price in the discount half, where trend pullbacks are usually bought.',
                (f"Next draw: buy-side liquidity {nxt.get('draw')}. Demand below {dem['bot']}–{dem['top']}." if dem else f"Next draw: {nxt.get('draw')}.")
                + f" Invalid on a close below {nxt.get('invalidation')}.",
                'Let price come to you.' if prem else 'Trend + discount + a reaction at demand is the classic swing long.')
    if trend == 'bearish':
        prem = dr['zone'] == 'premium'
        flip = it.get('flip_up')
        return (('Downtrend, rally into premium' if prem else 'Downtrend, near the lows'), 'dn',
                'Bearish structure and price has bounced into the upper half of the swing, where sellers usually return.' if prem else
                'Bearish structure near the lows: shorting is late, buying is early.',
                (f'Short-term turn starts on a close above {flip}. ' if flip else '') + f"Next draw below: {nxt.get('draw')}. Structure flips on a close above {nxt.get('invalidation')}.",
                'In downtrends, wait for the market to show the turn (sweep, then CHoCH) instead of guessing the bottom.')
    return ('No clear structure', 'gray', 'Not enough swings yet.', 'Wait for a break either way.', '')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('tickers'); ap.add_argument('market'); ap.add_argument('--positions'); ap.add_argument('--out', default=os.path.join(ROOT, 'data', 'desk.json'))
    a = ap.parse_args()
    tk = {d['t']: d for d in json.load(open(a.tickers))}
    mk = json.load(open(a.market))
    pm = json.load(open(os.path.join(ROOT, 'data', 'premarket.json')))
    today = dt.datetime.now(dt.timezone(dt.timedelta(hours=-5))).date().isoformat()
    quotes = {t: q for t, q in pm['quotes'].items() if (q.get('ts') or '').startswith(today)}
    op = {}
    opp = os.path.join(ROOT, 'data', 'options_plan.json')
    if os.path.exists(opp):
        op = {p['ticker']: p for p in json.load(open(opp)).get('plans', [])} | {'_hedges': json.load(open(opp)).get('hedges', {})}
    positions = json.load(open(a.positions)) if a.positions and os.path.exists(a.positions) else []
    pos = {p['ticker'].upper(): p for p in positions if p.get('ticker')}
    stats_p = os.path.join(ROOT, 'data', 'smc_stats.json')
    stats = json.load(open(stats_p)) if os.path.exists(stats_p) else None

    def price(t):
        c, _ = closes(t)
        q = quotes.get(t)
        return (q['last'] if q else c[-1]), c[-1], c

    out = dict(generated=dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%dT%H:%MZ'), prices_as_of=pm.get('fetched'),
               live=bool(quotes), desk=dict(action=(mk.get('regime_detail') or {}).get('action'), quality=(mk.get('regime_detail') or {}).get('quality'),
                                            headline=mk.get('headline'), asof=mk.get('asof')))
    # market
    idx = []
    for t in ('SPY', 'QQQ', 'IWM', 'DIA'):
        px, pc, c = price(t); idx.append(dict(t=t, px=r2(px), chg=r2(100 * (px / pc - 1))))
    sect = []
    for t in ('XLK', 'XLC', 'XLY', 'XLF', 'XLV', 'XLI', 'XLE', 'XLP', 'XLU', 'XLB', 'XLRE'):
        try:
            px, pc, c = price(t); sect.append(dict(t=t, chg=r2(100 * (px / pc - 1))))
        except Exception:
            pass
    sect.sort(key=lambda x: -x['chg'])
    aim = [m['t'] for m in (mk.get('ai') or {}).get('members', [])]
    aich = []
    for t in aim:
        try:
            px, pc, c = price(t); aich.append(100 * (px / pc - 1))
        except Exception:
            pass
    gauges = []
    for t, name, read in (('VIXY', 'Volatility (VIXY)', 'up = fear rising'), ('HYG', 'High-yield bonds (HYG)', 'up = risk appetite'),
                          ('TLT', 'Long Treasuries (TLT)', 'up = yields falling'), ('UUP', 'US dollar (UUP)', 'up = tighter conditions'), ('GLD', 'Gold (GLD)', 'up = hedging demand')):
        try:
            px, pc, c = price(t)
            gauges.append(dict(t=t, name=name, read=read, chg=r2(100 * (px / pc - 1)), chg5=r2(100 * (px / c[-6] - 1)), above50=bool(sma(c, 50) and px > sma(c, 50)), ref5=r2(c[-6])))
        except Exception:
            pass
    spy = smc.levels('SPY', stats)
    out['market'] = dict(indexes=idx, sectors_lead=sect[:3], sectors_lag=sect[-3:], ai_avg=r2(sum(aich) / len(aich)) if aich else None,
                         ai_state=(mk.get('ai') or {}).get('state'), ai_score=(mk.get('ai') or {}).get('score'),
                         risk=('risk-on' if sect and sect[0]['t'] in ('XLK', 'XLC', 'XLY') and sect[-1]['t'] in ('XLP', 'XLU', 'XLRE', 'XLV') else
                               'risk-off' if sect and sect[0]['t'] in ('XLP', 'XLU', 'XLV', 'XLRE') else 'mixed'),
                         spy=dict(structure=spy['trend'], zone=spy['dealing_range']['zone'], flip_up=spy['internal']['flip_up'],
                                  flip_down=spy['internal']['flip_down'], invalidation=spy['next']['invalidation'], draw=spy['next']['draw'],
                                  ma200=r2(sma(closes('SPY')[0], 200))),
                         watch=mk.get('watch', [])[:4], plan=mk.get('plan', [])[:4], gauges=gauges, ai_members=aim)
    # holdings
    hold, total_val, at_risk, ai_val = [], 0.0, 0.0, 0.0
    for t in HOLDINGS:
        try:
            px, pc, c = price(t)
        except Exception:
            continue
        lv = smc.levels(t, stats)
        d = tk.get(t, {}) | {'c': c}
        plans = (d.get('live') or []) + (d.get('watch') or [])
        sit = situation(px, lv, plans[0] if plans else None, d)
        above = sorted({x for x in [lv['internal']['flip_up'], d.get('bull_line'), (lv['supply_zones'][0]['bot'] if lv['supply_zones'] else None),
                                    r2(sma(c, 20)), r2(sma(c, 50)), r2(sma(c, 200))] if x and x > px})
        below = sorted({x for x in [lv['internal']['flip_down'], d.get('bear_line'), (lv['support_zones'][0]['top'] if lv['support_zones'] else None),
                                    lv['next']['draw'] if lv['trend'] == 'bearish' else None] if x and x < px}, reverse=True)
        h = dict(t=t, px=r2(px), chg=r2(100 * (px / pc - 1)), structure=lv['trend'], zone=lv['dealing_range']['zone'],
                 situation=sit[0], tone=sit[1], means=sit[2], watch=sit[3], tip=sit[4],
                 above=above[:3], below=below[:3], ma20=r2(sma(c, 20)), ma50=r2(sma(c, 50)), ma200=r2(sma(c, 200)),
                 supply=lv['supply_zones'][:1], demand=lv['support_zones'][:1], options=(op.get(t) or {}).get('verdict'),
                 vol_regime=(op.get(t) or {}).get('vol_regime'), hedge=(op.get('_hedges') or {}).get(t))
        p = pos.get(t)
        if p and p.get('shares'):
            sh, cost = float(p['shares']), float(p.get('cost') or 0)
            val = sh * px; total_val += val
            if t in AI: ai_val += val
            sup = below[0] if below else None
            risk_to = sh * (px - sup) if sup else None
            if risk_to: at_risk += risk_to
            h['position'] = dict(shares=sh, cost=cost, value=r2(val), pnl=r2(sh * (px - cost)) if cost else None,
                                 pnl_pct=r2(100 * (px / cost - 1)) if cost else None, support=sup, risk_to_support=r2(risk_to))
        hold.append(h)
    out['holdings'] = hold
    if total_val:
        acct = next((float(p['account']) for p in positions if p.get('account')), None)
        for h in hold:
            if h.get('position'): h['position']['weight'] = r2(100 * h['position']['value'] / total_val)
        out['risk'] = dict(total=r2(total_val), ai_share=r2(100 * ai_val / total_val), at_risk_to_support=r2(at_risk),
                           at_risk_pct=r2(100 * at_risk / total_val), account=acct,
                           notes=[n for n in [
                               f'{round(100 * ai_val / total_val)}% of the holdings move with the AI trade, so they tend to rise and fall together.' if ai_val / total_val > 0.5 else None,
                               max(((h['t'], h['position']['weight']) for h in hold if h.get('position')), key=lambda x: x[1], default=None) and
                               (lambda m: f'Largest position: {m[0]} at {m[1]}% of holdings.' if m[1] > 30 else None)(
                                   max(((h['t'], h['position']['weight']) for h in hold if h.get('position')), key=lambda x: x[1]))] if n])
    # setups
    st = []
    for x in (mk.get('top_targets') or [])[:6]:
        t = x['t']
        try:
            px, pc, c = price(t)
        except Exception:
            px = x.get('close')
        e = x.get('entry') or [None, None]
        where = None
        if e[0] and e[1]:
            where = 'in zone' if e[0] <= px <= e[1] else ('above zone' if px > e[1] else 'below zone')
        st.append(dict(t=t, action=x.get('action'), side=x.get('side'), entry=e, stop=x.get('stop'), t1=x.get('t1'), t2=x.get('t2'),
                       why=x.get('why'), px=r2(px), where=where, options=(op.get(t) or {}).get('verdict')))
    out['setups'] = st
    vr = [p.get('vol_regime') for k, p in op.items() if k != '_hedges' and p.get('vol_regime')]
    out['options_read'] = (f"Volatility high on {sum(1 for v in vr if v == 'high')} of {len(vr)} names: long options are expensive (they lost in testing in this regime)."
                           if vr else 'Options plan runs once the hourly update starts.')
    # Scanner reference for the whole universe (one row per ticker): last close, 20-day high/low, 50/200-day SMA, ATR%.
    sref = {}
    for fn in sorted(os.listdir(os.path.join(ROOT, 'data'))):
        if not fn.endswith('.csv') or fn.startswith('iv_'):
            continue
        try:
            rows = list(csv.DictReader(open(os.path.join(ROOT, 'data', fn))))[-260:]
            hh = [float(r['high']) for r in rows]; ll = [float(r['low']) for r in rows]; cc = [float(r['close']) for r in rows]
            if len(cc) < 60:
                continue
            tr = [max(hh[i] - ll[i], abs(hh[i] - cc[i - 1]), abs(ll[i] - cc[i - 1])) for i in range(len(cc) - 14, len(cc))]
            sref[fn[:-4]] = [r2(cc[-1]), r2(max(hh[-20:])), r2(min(ll[-20:])), r2(sum(cc[-50:]) / 50), r2(sum(cc[-200:]) / 200) if len(cc) >= 200 else None,
                             round(100 * sum(tr) / 14 / cc[-1], 2), rows[-1]['date']]
        except Exception:
            continue
    out['scan_ref'] = {'cols': ['close', 'hi20', 'lo20', 'sma50', 'sma200', 'atr_pct', 'date'], 'tickers': sref}
    # Options positioning per ticker for the private chart PDF (Tradier data: private desk only, never the group brief).
    ojp = os.path.join(ROOT, 'data', 'options.json')
    if os.path.exists(ojp):
        oj = json.load(open(ojp))
        keep = ('spot', 'gex', 'call_wall', 'put_wall', 'em_hi', 'em_lo')
        out['gex'] = {'asof': oj.get('fetched'), 'tickers': {t: {k: v.get(k) for k in keep} | {'iv': ((v.get('expiries') or {}).get('swing') or {}).get('atm_iv')}
                                                         for t, v in (oj.get('tickers') or {}).items()}}
    # Strategy bank from the nightly factory (scripts/factory.js): funnel counts, approved strategies, near misses.
    sbp = os.path.join(ROOT, 'data', 'strategy_bank.json')
    if os.path.exists(sbp):
        sb = json.load(open(sbp))
        out['strategy_bank'] = {k: sb.get(k) for k in ('generated', 'data_through', 'universe', 'bars', 'cost_pct_round_trip', 'trials', 'funnel', 'approved', 'near')}
    json.dump(out, open(a.out, 'w'), indent=1)
    print(json.dumps({k: out[k] for k in ('generated', 'live', 'desk')}), len(hold), 'holdings', len(st), 'setups')


if __name__ == '__main__':
    main()
