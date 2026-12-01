"""Options plan for the desk's setups and Braxton's holdings, using the rules the options backtest supports.

python3 scripts/options_plan.py <tickers.json> [options.json]  -> data/options_plan.json and a text summary

Rules (from scripts/options_sim.py, 32,000 validated setup trades priced with modeled IV; see data/options_sim.json):
  1. Implied volatility decides first. Long calls/puts made money when the stock's volatility sat in the bottom
     30% of its year (profit factor 1.2-1.7) and lost in the top 30% (0.6-0.76). High IV -> skip options.
  2. Breakouts (55-day, squeeze) are the best fit for calls; give them time: 60-90 days to expiry
     (14-day options lost money on breakouts once expiry before the exit is modeled correctly).
  3. Pullback setups (RSI2, 3-day selloff) gained almost nothing from options (PF 0.9-1.1): stock is the
     better vehicle unless IV is low.
  4. Capitulation bounces worked with 30-45 day calls (PF 1.3-1.4).
  5. Puts on the short setups lost money (PF ~0.5): no put buying from the short setups.
  6. Strike: 0.60-0.70 delta (smallest typical loss); ATM (0.50) only when IV is low.
  7. Liquidity: open interest >= 500 and bid/ask spread <= 5% of mid (10% is the hard limit).
  8. Breakeven at expiry must sit inside target 2, and the projected option P&L at target 1 vs at the stop
     gives the trade's own reward:risk.
Research only: reference contracts, never recommendations.
"""
import csv, json, math, os, sys, datetime as dt
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
HOLDINGS = ["IREN", "NBIS", "NVDA", "OKLO", "GOOG", "ORCL"]
R = 0.04


def N(x): return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def bs(S, K, T, v, call):
    if T <= 0: return max(0.0, (S - K) if call else (K - S))
    v = max(v, 0.05); d1 = (math.log(S / K) + (R + v * v / 2) * T) / (v * math.sqrt(T)); d2 = d1 - v * math.sqrt(T)
    return S * N(d1) - K * math.exp(-R * T) * N(d2) if call else K * math.exp(-R * T) * N(-d2) - S * N(-d1)


def hv_rank(t):
    """Realized-vol percentile over the past year (proxy for IV rank until the IV history builds up)."""
    try:
        c = [float(r['close']) for r in csv.DictReader(open(os.path.join(ROOT, 'data', f'{t}.csv')))]
    except Exception:
        return None, None
    lr = [math.log(c[i] / c[i - 1]) for i in range(1, len(c))]
    hv = []
    for i in range(20, len(lr) + 1):
        w = lr[i - 20:i]; m = sum(w) / 20
        hv.append(math.sqrt(sum((x - m) ** 2 for x in w) / 19) * math.sqrt(252))
    yr = hv[-252:]
    if len(yr) < 60: return None, None
    return round(100 * sum(1 for x in yr if x <= yr[-1]) / len(yr)), round(100 * yr[-1], 1)


def iv_rank(t, iv_now):
    p = os.path.join(ROOT, 'data', 'iv_history.csv')
    if not os.path.exists(p) or iv_now is None: return None
    xs = [float(r['atm_iv']) for r in csv.DictReader(open(p)) if r['ticker'] == t and r['atm_iv']]
    if len(xs) < 20: return None
    lo, hi = min(xs), max(xs)
    return round(100 * (iv_now - lo) / (hi - lo)) if hi > lo else 50


def kind_of(setup):
    s = (setup or '').lower()
    if 'short' in s: return 'short'
    if 'breakout' in s: return 'breakout'
    if 'capitulation' in s: return 'capitulation'
    if s: return 'pullback'
    return None


def plan_for(t, d, o):
    plans = (d.get('live') or []) + (d.get('watch') or [])
    p = plans[0] if plans else None
    spot = (o or {}).get('spot') or d.get('close')
    out = dict(ticker=t, spot=spot, holding=t in HOLDINGS)
    sw = ((o or {}).get('expiries') or {}).get('swing') or {}
    ivr = iv_rank(t, sw.get('atm_iv'))
    hvr, hv = hv_rank(t)
    rank, src = (ivr, 'IV rank') if ivr is not None else (hvr, 'volatility rank (realized, until IV history builds)')
    regime = None if rank is None else 'low' if rank < 30 else 'high' if rank > 70 else 'mid'
    out.update(vol_rank=rank, vol_rank_source=src, vol_regime=regime, atm_iv=sw.get('atm_iv'), hv20=hv,
               exp_move_pct=sw.get('exp_move_pct'), exp_move_by=sw.get('exp'))
    if not p:
        out['verdict'] = 'No validated setup: no options edge to use here.'
        return out
    k = kind_of(p.get('setup')); call = p.get('side') != 'short'
    out.update(setup=p.get('setup'), status=p.get('status'), side=p.get('side'), entry=[p.get('entry_lo'), p.get('entry_hi')],
               stop=p.get('stop'), t1=p.get('t1'), t2=p.get('t2'), max_days=p.get('max_days'))
    if k == 'short':
        out['verdict'] = 'Skip puts: buying puts on the short setups lost money in testing (profit factor ~0.5). Stock short or no trade.'
        return out
    if regime == 'high':
        out['verdict'] = f'Skip options: volatility is in the top 30% of its year ({rank}th pct). Every long-option structure lost money in that regime in testing; stock or wait.'
        return out
    if k == 'pullback' and regime != 'low':
        out['verdict'] = 'Stock is the better vehicle: on pullback setups options gained almost nothing in testing unless volatility was low.'
        return out
    dte_lo, dte_hi = (55, 120) if k == 'breakout' else (28, 50)
    tgt_delta = 0.50 if regime == 'low' and k == 'breakout' else 0.65
    cands = [c for c in (o or {}).get('candidates', []) if c['type'] == ('call' if call else 'put') and dte_lo <= c['dte'] <= dte_hi]
    if not cands:
        out['verdict'] = f'{"Calls" if call else "Puts"} fit this setup ({dte_lo}-{dte_hi} days, ~{tgt_delta:.2f} delta), but no option chain is loaded yet.' + \
                         ('' if o else ' Options data starts once the Tradier token is set up.')
        return out
    # rank: delta closeness, then liquidity, then spread
    def score(c):
        liq = (c['oi'] or 0) >= 500; tight = (c['spread_pct'] or 99) <= 5
        return (abs(abs(c['delta']) - tgt_delta) + (0 if liq else 0.15) + (0 if tight else 0.1))
    best = min(cands, key=score)
    iv = (best['iv'] or 40) / 100
    T0 = best['dte'] / 365; hold = (p.get('max_days') or 10) / 252 * 1.4
    m = best['mid'] or best['ask']
    est = lambda S: bs(S, best['strike'], max(T0 - hold / 2, 1 / 365), iv, call)
    at_t1 = est(p['t1']) if p.get('t1') else None
    at_stop = est(p['stop']) if p.get('stop') else None
    flags = []
    if (best['oi'] or 0) < 500: flags.append(f"thin open interest ({best['oi']})")
    if (best['spread_pct'] or 99) > 10: flags.append(f"wide spread ({best['spread_pct']}%)")
    elif (best['spread_pct'] or 99) > 5: flags.append(f"spread {best['spread_pct']}% (use a limit at mid)")
    if p.get('t2') and best['breakeven'] and ((call and best['breakeven'] > p['t2']) or (not call and best['breakeven'] < p['t2'])):
        flags.append('breakeven sits beyond target 2')
    gain = round(100 * (at_t1 / m - 1)) if at_t1 and m else None
    loss = round(100 * (at_stop / m - 1)) if at_stop is not None and m else None
    out['contract'] = best | dict(cost_per_contract=round(100 * m, 2) if m else None, est_pct_at_t1=gain, est_pct_at_stop=loss,
                                  option_rr=round(gain / -loss, 2) if gain and loss and loss < 0 else None)
    why = {'breakout': 'Breakouts were the best fit for calls in testing when given 60-90 days',
           'capitulation': 'Capitulation bounces worked with 30-45 day calls in testing',
           'pullback': 'Pullback setups only paid with options when volatility was low, as it is now'}[k]
    out['verdict'] = (f"Reference {best['type']}: {best['exp']} {best['strike']} ({best['dte']}d, Δ{best['delta']}), mid {m} "
                      f"(${out['contract']['cost_per_contract']}/contract), breakeven {best['breakeven']}. {why}. "
                      + (f"Est. {gain:+d}% at T1 vs {loss:+d}% at the stop. " if gain is not None and loss is not None else '')
                      + ('Flags: ' + '; '.join(flags) + '.' if flags else 'Liquidity OK.'))
    out['flags'] = flags
    return out


def hedge_for(t, d, o):
    """Holdings: cost of ~0.30-delta protection 30-45 days out, and a covered-call reference at ~0.30 delta."""
    if not o: return None
    puts = [c for c in o.get('candidates', []) if c['type'] == 'put' and 28 <= c['dte'] <= 50]
    calls = [c for c in o.get('candidates', []) if c['type'] == 'call' and 28 <= c['dte'] <= 50]
    res = {}
    if puts:
        pp = min(puts, key=lambda c: abs(abs(c['delta']) - 0.30))
        res['protective_put'] = dict(exp=pp['exp'], strike=pp['strike'], mid=pp['mid'], delta=pp['delta'],
                                     cost_pct_of_stock=round(100 * (pp['mid'] or 0) / o['spot'], 2), protects_below=pp['strike'])
    if calls:
        cc = min(calls, key=lambda c: abs(c['delta'] - 0.30))
        res['covered_call'] = dict(exp=cc['exp'], strike=cc['strike'], mid=cc['mid'], delta=cc['delta'],
                                   income_pct=round(100 * (cc['mid'] or 0) / o['spot'], 2), caps_above=cc['strike'])
    return res or None


if __name__ == '__main__':
    tk = {d['t']: d for d in json.load(open(sys.argv[1]))}
    opt = {}
    if len(sys.argv) > 2 and os.path.exists(sys.argv[2]):
        opt = json.load(open(sys.argv[2])).get('tickers', {})
    watch = [t.strip().upper() for t in open(os.path.join(ROOT, 'options_watch.txt')) if t.strip() and not t.startswith('#')]
    names = [t for t in watch if t in tk] + [t for t, d in tk.items() if t not in watch and ((d.get('live') or d.get('watch')))]
    res = dict(generated=dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%dT%H:%MZ'), plans=[], hedges={})
    for t in names:
        res['plans'].append(plan_for(t, tk[t], opt.get(t)))
    for t in HOLDINGS:
        h = hedge_for(t, tk.get(t, {}), opt.get(t))
        if h: res['hedges'][t] = h
    json.dump(res, open(os.path.join(ROOT, 'data', 'options_plan.json'), 'w'), indent=1)
    for p in res['plans']:
        if p.get('setup') or p['holding']:
            print(f"{p['ticker']}: {p.get('setup') or '(holding, no setup)'} · vol {p['vol_regime']} ({p['vol_rank']}) → {p['verdict']}")
    for t, h in res['hedges'].items():
        print(t, h)
