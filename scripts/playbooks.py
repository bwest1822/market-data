"""Desk Pro v2 research engine: strategy playbooks A-F with a deterministic setup lifecycle (state machine),
evaluated on daily bars with weekly higher-timeframe structure built only from COMPLETED weeks.

Usage:
  python3 scripts/playbooks.py backtest            -> data/playbook_stats.json (+ data/playbook_trades.csv)
  python3 scripts/playbooks.py live [TICKERS...]   -> data/playbook_live.json (open setups and their states today)

Research only: this file never sends orders. Rules are fixed up front (not optimized); every rule lives in RULES below
and every playbook carries an ID and version so results can be traced to the exact rules that produced them.
"""
import os, sys, csv, json, math, random, datetime as dt
from collections import defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, 'data')

# ---------------------------------------------------------------- rules (one place, versioned) ----------
RULES = dict(
    version='2.0.0',
    swing_len=3,            # daily swing high/low: higher/lower than 3 bars on each side (confirmed 3 bars later)
    weekly_swing_len=2,     # weekly swings for higher-timeframe structure
    atr_len=14,
    fvg_min_atr=0.25,       # fair value gap must be at least 0.25 x ATR
    disp_range_atr=1.2,     # displacement: bar range >= 1.2 x ATR ...
    disp_body_frac=0.6,     # ... body >= 60% of the range, closing in the move's direction
    sweep_window=10,        # bars allowed between a sweep and the CHoCH that confirms it
    retest_window=15,       # bars allowed for the retest after the setup is confirmed
    min_room_r=2.0,         # need at least 2R of room to the next opposing liquidity / resistance
    target_r_cap=3.0,       # target = next opposing liquidity, capped at 3R
    time_stop=20,           # exit at the close after 20 bars in the trade
    cooldown=5,             # bars after a setup ends before the same playbook can arm again on that ticker
    stop_buffer_atr=0.1,    # stops sit 0.1 x ATR beyond the structural invalidation
    min_stop_atr=0.5,       # but never closer than 0.5 x ATR to the fill (tighter stops are noise and slippage)
    cost_pct=0.10,          # round-trip slippage + fees for stock, % of price (0.05% each side)
    breakout_len=55, breakout_vol_mult=1.2, breakout_retest_atr=0.25, breakout_fail_atr=0.5,
    range_len=40, range_min_atr=3.0, range_max_atr=8.0, range_touch_atr=0.5, range_min_touches=2,
    oos_start='2016-01-01',  # in-sample before, out-of-sample from this date
    frozen='2026-12-04',     # rules frozen: every trade entered from this date is a true forward test
)
# Risk limits enforced by the qualification layer (Phase 3) and the approval gate (Phase 5). Defaults; edit to taste.
RISK = dict(risk_per_trade_pct=0.5, max_risk_per_trade_pct=1.0, max_daily_loss_pct=2.0, max_weekly_loss_pct=4.0,
            max_open_positions=3, max_positions_per_ticker=1, max_option_premium_pct=1.0, max_position_value_pct=25.0,
            red_light='no new entries', yellow_light='half risk', earnings_blackout_days=3, require_approval=True)
PLAYBOOKS = {
    'A': dict(id='A', version='2.0.0', name='Bullish liquidity sweep reversal', side=1, deploy='paper'),
    'B': dict(id='B', version='2.0.0', name='Bearish liquidity sweep reversal', side=-1, deploy='research'),
    'C': dict(id='C', version='2.0.0', name='Bullish trend continuation', side=1, deploy='paper'),
    'D': dict(id='D', version='2.0.0', name='Bearish trend continuation', side=-1, deploy='research'),
    'E': dict(id='E', version='2.0.0', name='Breakout and retest (55-day)', side=1, deploy='paper'),
    'F': dict(id='F', version='2.0.0', name='Range reversion (long from range low)', side=1, deploy='research'),
}
STATES = ['IDLE', 'WATCHING', 'LIQUIDITY_APPROACHING', 'LIQUIDITY_SWEPT', 'STRUCTURE_CONFIRMED', 'WAITING_FOR_RETEST',
          'RETEST_DETECTED', 'ENTRY_CONFIRMED', 'QUALIFICATION_PENDING', 'QUALIFIED', 'REJECTED', 'APPROVAL_PENDING',
          'ORDER_SUBMITTED', 'PARTIALLY_FILLED', 'POSITION_OPEN', 'MANAGING_POSITION', 'EXIT_PENDING', 'CLOSED',
          'INVALIDATED', 'EXPIRED', 'COOLDOWN']
FUNNEL = defaultdict(lambda: defaultdict(int))   # playbook -> how setups ended (or 'entered')
SKIP = {'VIXY', 'UUP', 'TLT', 'HYG', 'GLD'}   # macro gauges, not trade candidates


# ---------------------------------------------------------------- data and primitives ------------------
def load(t):
    p = os.path.join(DATA, f'{t}.csv')
    if not os.path.exists(p):
        return None
    D, O, H, L, C, V = [], [], [], [], [], []
    for r in csv.DictReader(open(p)):
        try:
            o, h, l, c = float(r['open']), float(r['high']), float(r['low']), float(r['close'])
        except (ValueError, KeyError):
            continue
        if not (h >= l > 0):
            continue
        D.append(r['date']); O.append(o); H.append(h); L.append(l); C.append(c); V.append(float(r.get('volume') or 0))
    return dict(D=D, O=O, H=H, L=L, C=C, V=V) if len(D) > 300 else None


def atr(H, L, C, n):
    out, tr = [None] * len(C), []
    for i in range(len(C)):
        tr.append(max(H[i] - L[i], abs(H[i] - C[i - 1]) if i else 0, abs(L[i] - C[i - 1]) if i else 0))
        if i >= n:
            out[i] = sum(tr[i - n + 1:i + 1]) / n
    return out


def sma(x, n):
    out, s = [None] * len(x), 0.0
    for i, v in enumerate(x):
        s += v
        if i >= n:
            s -= x[i - n]
        if i >= n - 1:
            out[i] = s / n
    return out


def swings(H, L, n):
    """Confirmed swings: a swing at bar j is only known at bar j+n. Returns per-bar lists of (bar, price) confirmed AT that bar."""
    hi_at, lo_at = defaultdict(list), defaultdict(list)
    for j in range(n, len(H) - n):
        if H[j] == max(H[j - n:j + n + 1]) and H[j] > max(H[j - n:j]):
            hi_at[j + n].append((j, H[j]))
        if L[j] == min(L[j - n:j + n + 1]) and L[j] < min(L[j - n:j]):
            lo_at[j + n].append((j, L[j]))
    return hi_at, lo_at


def structure(H, L, C, n):
    """Per bar: trend (+1/-1/0), last confirmed swing high/low, event ('BOS'/'CHoCH' up/down on a close beyond the swing)."""
    hi_at, lo_at = swings(H, L, n)
    trend, sh, sl = 0, None, None
    T, SH, SL, EV = [], [], [], []
    for i in range(len(C)):
        for s in hi_at.get(i, []): sh = s
        for s in lo_at.get(i, []): sl = s
        ev = None
        if sh and C[i] > sh[1]:
            ev = ('BOS' if trend == 1 else 'CHoCH', 1, sh[1]); trend = 1; sh = None
        elif sl and C[i] < sl[1]:
            ev = ('BOS' if trend == -1 else 'CHoCH', -1, sl[1]); trend = -1; sl = None
        T.append(trend); SH.append(sh); SL.append(sl); EV.append(ev)
    return T, SH, SL, EV


def weekly_trend(d):
    """Weekly structure from completed weeks only: value at daily bar i = trend as of the last week that ended BEFORE bar i's week."""
    D, H, L, C = d['D'], d['H'], d['L'], d['C']
    wk, wH, wL, wC, idx = [], [], [], [], []
    for i, ds in enumerate(D):
        y, w, _ = dt.date.fromisoformat(ds).isocalendar()
        if not wk or wk[-1] != (y, w):
            wk.append((y, w)); wH.append(H[i]); wL.append(L[i]); wC.append(C[i])
        else:
            wH[-1] = max(wH[-1], H[i]); wL[-1] = min(wL[-1], L[i]); wC[-1] = C[i]
        idx.append(len(wk) - 1)
    wT, _, _, _ = structure(wH, wL, wC, RULES['weekly_swing_len'])
    return [wT[k - 1] if k >= 1 else 0 for k in idx]


def features(d):
    H, L, C, O, V = d['H'], d['L'], d['C'], d['O'], d['V']
    A = atr(H, L, C, RULES['atr_len'])
    T, SH, SL, EV = structure(H, L, C, RULES['swing_len'])
    hi_at, lo_at = swings(H, L, RULES['swing_len'])
    # liquidity pools: confirmed swing lows/highs not yet traded through
    pools_lo, pools_hi, PL, PH = [], [], [], []
    for i in range(len(C)):
        pools_lo += [p for _, p in lo_at.get(i, [])]
        pools_hi += [p for _, p in hi_at.get(i, [])]
        PL.append(list(pools_lo)); PH.append(list(pools_hi))
        pools_lo = [p for p in pools_lo if L[i] > p]
        pools_hi = [p for p in pools_hi if H[i] < p]
    disp = [None] * len(C)
    for i in range(len(C)):
        if A[i]:
            rng, body = H[i] - L[i], abs(C[i] - O[i])
            if rng >= RULES['disp_range_atr'] * A[i] and body >= RULES['disp_body_frac'] * rng:
                disp[i] = 1 if C[i] > O[i] else -1
    fvg = [None] * len(C)   # (dir, top, bottom) created at bar i
    for i in range(2, len(C)):
        if A[i]:
            if L[i] > H[i - 2] and L[i] - H[i - 2] >= RULES['fvg_min_atr'] * A[i]:
                fvg[i] = (1, L[i], H[i - 2])
            elif H[i] < L[i - 2] and L[i - 2] - H[i] >= RULES['fvg_min_atr'] * A[i]:
                fvg[i] = (-1, L[i - 2], H[i])
    return dict(A=A, T=T, SH=SH, SL=SL, EV=EV, PL=PL, PH=PH, disp=disp, fvg=fvg,
                s50=sma(C, 50), s200=sma(C, 200), v20=sma(V, 20), WT=weekly_trend(d))


# ---------------------------------------------------------------- lifecycle ----------------------------
class Setup:
    """One setup instance moving through the lifecycle. Every transition is logged with bar, date, price and reason."""
    seq = 0

    def __init__(self, pb, t, i, d):
        Setup.seq += 1
        self.id = f"{pb['id']}-{t}-{d['D'][i]}-{Setup.seq}"
        self.pb, self.t, self.side = pb, t, pb['side']
        self.state, self.log = 'IDLE', []
        self.entry = self.stop = self.target = self.zone = None
        self.start, self.anchor, self.fill_bar, self.fill_px = i, i, None, None
        self.ctx = {}

    def go(self, state, i, d, reason):
        assert state in STATES, state
        self.log.append(dict(state=state, date=d['D'][i], bar=i, price=round(d['C'][i], 4), tf='1D', reason=reason))
        self.state = state
        if state in ('INVALIDATED', 'EXPIRED', 'REJECTED'):
            FUNNEL[self.pb['id']][state.lower() + ': ' + reason.split(' (')[0].split(':')[0][:60]] += 1
        elif state == 'POSITION_OPEN':
            FUNNEL[self.pb['id']]['entered'] += 1


def run_playbook(pid, t, d, f, spy_reg):
    """Walk bars forward once. Returns closed trades and setups still open at the last bar."""
    pb = PLAYBOOKS[pid]
    H, L, C, O, V, D = d['H'], d['L'], d['C'], d['O'], d['V'], d['D']
    A = f['A']
    n = len(C)
    trades, live = [], []
    cur, cool_until = None, -1
    last_sweep = None  # (bar, price, pool) for A/B/F
    for i in range(205, n):
        a = A[i]
        if not a:
            continue
        side = pb['side']
        # ---------------- manage an open position (fills on the bar after ENTRY_CONFIRMED) -------------
        if cur and cur.state in ('POSITION_OPEN', 'MANAGING_POSITION'):
            if cur.state == 'POSITION_OPEN':
                cur.go('MANAGING_POSITION', i, d, 'position under management')
            exit_px, why = None, None
            if side == 1:
                if O[i] <= cur.stop: exit_px, why = O[i], 'gap through stop'
                elif L[i] <= cur.stop: exit_px, why = cur.stop, 'stop'
                elif O[i] >= cur.target: exit_px, why = O[i], 'gap through target'
                elif H[i] >= cur.target: exit_px, why = cur.target, 'target'
            else:
                if O[i] >= cur.stop: exit_px, why = O[i], 'gap through stop'
                elif H[i] >= cur.stop: exit_px, why = cur.stop, 'stop'
                elif O[i] <= cur.target: exit_px, why = O[i], 'gap through target'
                elif L[i] <= cur.target: exit_px, why = cur.target, 'target'
            if exit_px is None and i - cur.fill_bar >= RULES['time_stop']:
                exit_px, why = C[i], f"time stop ({RULES['time_stop']} bars)"
            if exit_px is not None:
                cur.go('EXIT_PENDING', i, d, why)
                risk = abs(cur.fill_px - cur.stop)
                gross = side * (exit_px - cur.fill_px) / risk
                cost_r = (RULES['cost_pct'] / 100) * cur.fill_px / risk
                trades.append(dict(id=cur.id, pb=pid, t=t, entry_date=D[cur.fill_bar], exit_date=D[i], entry=round(cur.fill_px, 4),
                                   stop=round(cur.stop, 4), target=round(cur.target, 4), exit=round(exit_px, 4), why=why,
                                   r_gross=round(gross, 3), r_net=round(gross - cost_r, 3), bars=i - cur.fill_bar,
                                   spy_up=spy_reg.get(D[cur.fill_bar]), risk_atr=round(risk / A[cur.fill_bar], 2)))
                cur.go('CLOSED', i, d, f"{why}: {round(gross - cost_r, 2)}R net")
                cur.go('COOLDOWN', i, d, f"{RULES['cooldown']} bars before re-arming")
                cur, cool_until = None, i + RULES['cooldown']
            continue
        # ---------------- fill a confirmed entry at the next open ----------------
        if cur and cur.state == 'ORDER_SUBMITTED':
            px = O[i]
            if (side == 1 and px <= cur.stop) or (side == -1 and px >= cur.stop):
                cur.go('INVALIDATED', i, d, 'opened through the stop before fill'); cur, cool_until = None, i + RULES['cooldown']; continue
            # re-anchor risk and target at the actual fill: minimum stop distance, target capped at target_r_cap from the fill
            if abs(px - cur.stop) < RULES['min_stop_atr'] * a:
                cur.stop = px - side * RULES['min_stop_atr'] * a
            risk = abs(px - cur.stop)
            cap = px + side * RULES['target_r_cap'] * risk
            cur.target = min(cur.target, cap) if side == 1 else max(cur.target, cap)
            min_room = 1.5 if pid == 'F' else RULES['min_room_r']
            if risk <= 0 or side * (cur.target - px) / risk < min_room * 0.75:
                cur.go('REJECTED', i, d, 'gap left too little room at the fill'); cur, cool_until = None, i + RULES['cooldown']; continue
            cur.fill_bar, cur.fill_px = i, px
            cur.go('POSITION_OPEN', i, d, f'filled at the open {round(px, 2)}')
            continue
        # ---------------- setups in progress ----------------
        if cur:
            step_setup(pid, cur, i, d, f)
            if cur.state in ('INVALIDATED', 'EXPIRED', 'REJECTED'):
                cur, cool_until = None, i + RULES['cooldown']
            continue
        if i < cool_until:
            continue
        # ---------------- detection: arm a new setup ----------------
        cur = detect(pid, t, i, d, f)
    if cur and cur.state not in ('CLOSED', 'INVALIDATED', 'EXPIRED', 'REJECTED'):
        live.append(cur)
    return trades, live


def room_ok(side, entry, stop, f, i, d):
    """Room to the next opposing liquidity: nearest untaken swing high (long) / low (short) beyond the entry."""
    risk = abs(entry - stop)
    if risk <= 0:
        return None, 0
    if side == 1:
        opp = [p for p in f['PH'][i] if p > entry]
        tgt_liq = min(opp) if opp else None
    else:
        opp = [p for p in f['PL'][i] if p < entry]
        tgt_liq = max(opp) if opp else None
    cap = entry + side * RULES['target_r_cap'] * risk
    tgt = cap if tgt_liq is None else (min(tgt_liq, cap) if side == 1 else max(tgt_liq, cap))
    return tgt, side * (tgt - entry) / risk


def detect(pid, t, i, d, f):
    H, L, C, O, V = d['H'], d['L'], d['C'], d['O'], d['V']
    a, side = f['A'][i], PLAYBOOKS[pid]['side']
    pb = PLAYBOOKS[pid]
    if pid in ('A', 'B'):
        pools = f['PL'][i] if side == 1 else f['PH'][i]
        swept = [p for p in pools if (L[i] < p < C[i])] if side == 1 else [p for p in pools if (C[i] < p < H[i])]
        if swept:
            s = Setup(pb, t, i, d)
            s.go('WATCHING', i, d, 'liquidity pool near price')
            s.go('LIQUIDITY_SWEPT', i, d, f"swept {'sell' if side == 1 else 'buy'}-side liquidity {round(swept[0], 2)} and closed back inside")
            s.ctx.update(sweep_bar=i, sweep_px=L[i] if side == 1 else H[i], disp=False)
            s.stop = (L[i] - RULES['stop_buffer_atr'] * a) if side == 1 else (H[i] + RULES['stop_buffer_atr'] * a)
            return s
    elif pid in ('C', 'D'):
        if f['WT'][i] == side and f['T'][i] == side and f['SH'][i] and f['SL'][i]:
            hi, lo = f['SH'][i][1], f['SL'][i][1]
            if hi > lo:
                eq = (hi + lo) / 2
                in_zone = (L[i] <= eq) if side == 1 else (H[i] >= eq)
                if in_zone:
                    s = Setup(pb, t, i, d)
                    s.go('WATCHING', i, d, 'weekly and daily structure aligned')
                    s.go('RETEST_DETECTED', i, d, f"pullback into {'discount' if side == 1 else 'premium'} (equilibrium {round(eq, 2)})")
                    s.stop = (lo - RULES['stop_buffer_atr'] * a) if side == 1 else (hi + RULES['stop_buffer_atr'] * a)
                    s.ctx.update(range_hi=hi, range_lo=lo)
                    return s
    elif pid == 'E':
        n = RULES['breakout_len']
        if i > n and f['v20'][i]:
            lvl = max(H[i - n:i])
            if C[i] > lvl and C[i - 1] <= lvl and V[i] >= RULES['breakout_vol_mult'] * f['v20'][i] and f['disp'][i] == 1:
                s = Setup(pb, t, i, d)
                s.go('WATCHING', i, d, f'55-day high {round(lvl, 2)}')
                s.go('STRUCTURE_CONFIRMED', i, d, 'daily close above the 55-day high on volume with displacement')
                s.go('WAITING_FOR_RETEST', i, d, 'wait for a retest of the breakout level')
                s.ctx.update(level=lvl, confirm_bar=i)
                return s
    elif pid == 'F':
        n = RULES['range_len']
        if i > n + 5:
            hi, lo = max(H[i - n:i - 1]), min(L[i - n:i - 1])
            w = hi - lo
            if RULES['range_min_atr'] * a <= w <= RULES['range_max_atr'] * a and f['WT'][i] != -1:
                tz = RULES['range_touch_atr'] * a
                th = sum(1 for k in range(i - n, i - 1) if H[k] >= hi - tz and (k == i - n or H[k - 1] < hi - tz))
                tl = sum(1 for k in range(i - n, i - 1) if L[k] <= lo + tz and (k == i - n or L[k - 1] > lo + tz))
                if th >= RULES['range_min_touches'] and tl >= RULES['range_min_touches'] and L[i] < lo < C[i]:
                    s = Setup(pb, t, i, d)
                    s.go('WATCHING', i, d, f'range {round(lo, 2)}-{round(hi, 2)} with repeated touches')
                    s.go('LIQUIDITY_SWEPT', i, d, f'swept the range low {round(lo, 2)} and closed back inside')
                    s.stop = L[i] - RULES['stop_buffer_atr'] * a
                    s.ctx.update(range_hi=hi, range_lo=lo, sweep_bar=i)
                    return s
    return None


def step_setup(pid, s, i, d, f):
    H, L, C, O = d['H'], d['L'], d['C'], d['O']
    a, side = f['A'][i], s.side
    # invalidation before entry: close through the stop
    if s.stop is not None and ((side == 1 and C[i] < s.stop) or (side == -1 and C[i] > s.stop)):
        s.go('INVALIDATED', i, d, 'closed through the invalidation level before entry'); return
    if pid in ('A', 'B'):
        if s.state == 'LIQUIDITY_SWEPT':
            if f['disp'][i] == side:
                s.ctx['disp'] = True
            ev = f['EV'][i]
            if ev and ev[0] == 'CHoCH' and ev[1] == side:
                if not s.ctx['disp']:
                    s.go('REJECTED', i, d, 'CHoCH without displacement'); return
                s.go('STRUCTURE_CONFIRMED', i, d, f"{'bullish' if side == 1 else 'bearish'} CHoCH through {round(ev[2], 2)} after displacement")
                s.ctx['confirm_bar'] = i
                # zone: newest FVG in the move's direction formed since the sweep
                for k in range(i, s.ctx['sweep_bar'], -1):
                    z = f['fvg'][k]
                    if z and z[0] == side:
                        s.zone = (z[1], z[2]); break
                if not s.zone:
                    s.go('REJECTED', i, d, 'no fair value gap formed in the displacement leg'); return
                s.go('WAITING_FOR_RETEST', i, d, f'wait for a retest of the FVG {round(s.zone[1], 2)}-{round(s.zone[0], 2)}')
            elif i - s.ctx['sweep_bar'] > RULES['sweep_window']:
                s.go('EXPIRED', i, d, f"no CHoCH within {RULES['sweep_window']} bars of the sweep")
            return
        if s.state == 'WAITING_FOR_RETEST':
            top, bot = s.zone
            touched = (L[i] <= top) if side == 1 else (H[i] >= bot)
            if touched:
                s.go('RETEST_DETECTED', i, d, 'price traded back into the FVG')
                held = (C[i] >= bot and C[i] > O[i]) if side == 1 else (C[i] <= top and C[i] < O[i])
                if held:
                    confirm_entry(s, i, d, f, f"retest held: closed {'up' if side == 1 else 'down'} without closing through the zone")
                else:
                    s.go('WAITING_FOR_RETEST', i, d, 'touched but no confirmation candle yet')
                return
            tgt, room = room_ok(side, C[i], s.stop, f, i, d)
            if tgt is not None and side * (C[i] - tgt) >= 0:
                s.go('EXPIRED', i, d, 'target reached before any retest (no chase)'); return
            if i - s.ctx['confirm_bar'] > RULES['retest_window']:
                s.go('EXPIRED', i, d, f"no retest within {RULES['retest_window']} bars")
            return
    elif pid in ('C', 'D'):
        if f['T'][i] != side:
            s.go('INVALIDATED', i, d, 'daily structure flipped against the trade'); return
        confirm = (C[i] > H[i - 1] and C[i] > O[i]) if side == 1 else (C[i] < L[i - 1] and C[i] < O[i])
        if confirm:
            confirm_entry(s, i, d, f, f"continuation candle: close {'above the prior high' if side == 1 else 'below the prior low'}")
        elif i - s.start > RULES['retest_window']:
            s.go('EXPIRED', i, d, 'no continuation confirmation in time')
    elif pid == 'E':
        lvl = s.ctx['level']
        if C[i] < lvl - RULES['breakout_fail_atr'] * a:
            s.go('INVALIDATED', i, d, 'failed breakout: closed back below the level'); return
        if L[i] <= lvl + RULES['breakout_retest_atr'] * a:
            s.go('RETEST_DETECTED', i, d, f'retest of the breakout level {round(lvl, 2)}')
            if C[i] > lvl and C[i] > O[i]:
                s.stop = min(L[i], lvl) - RULES['stop_buffer_atr'] * a
                confirm_entry(s, i, d, f, 'breakout accepted: retest held above the level')
            else:
                s.go('WAITING_FOR_RETEST', i, d, 'retest without acceptance yet')
            return
        if i - s.ctx['confirm_bar'] > RULES['retest_window']:
            s.go('EXPIRED', i, d, 'no retest of the breakout level (no chase)')
    elif pid == 'F':
        if s.state == 'LIQUIDITY_SWEPT':
            if C[i] > O[i] and C[i] > H[i - 1]:
                eq = (s.ctx['range_hi'] + s.ctx['range_lo']) / 2
                risk = C[i] - s.stop
                if risk <= 0 or (eq - C[i]) / risk < 1.5:
                    s.go('REJECTED', i, d, 'less than 1.5R of room to the range midpoint'); return
                s.target_override = eq
                confirm_entry(s, i, d, f, 'rejection confirmed: closed back up above the prior high')
            elif i - s.ctx['sweep_bar'] > 5:
                s.go('EXPIRED', i, d, 'no rejection within 5 bars of the sweep')


def confirm_entry(s, i, d, f, reason):
    C = d['C']
    s.go('ENTRY_CONFIRMED', i, d, reason)
    s.go('QUALIFICATION_PENDING', i, d, 'checking room to target and reward-to-risk')
    tgt = getattr(s, 'target_override', None)
    if tgt is None:
        tgt, room = room_ok(s.side, C[i], s.stop, f, i, d)
    else:
        room = (tgt - C[i]) / (C[i] - s.stop)
    min_room = 1.5 if s.pb['id'] == 'F' else RULES['min_room_r']
    if tgt is None or room < min_room:
        s.go('REJECTED', i, d, f'only {round(room, 2)}R of room to the next opposing liquidity (need {min_room}R)'); return
    s.target, s.entry = tgt, C[i]
    s.go('QUALIFIED', i, d, f'{round(room, 2)}R of room; target {round(tgt, 2)}')
    # research engine: approval is simulated as granted so the full rule set can be scored; live use requires you to approve
    s.go('APPROVAL_PENDING', i, d, 'research: auto-approved for scoring')
    s.go('ORDER_SUBMITTED', i, d, 'enter at the next open')


# ---------------------------------------------------------------- statistics ---------------------------
def stats(rows):
    if not rows:
        return dict(n=0)
    r = [x['r_net'] for x in rows]
    wins = [x for x in r if x > 0]
    gp, gl = sum(x for x in r if x > 0), -sum(x for x in r if x < 0)
    eq = peak = dd = 0.0
    for x in sorted(rows, key=lambda z: z['exit_date']):
        eq += x['r_net']; peak = max(peak, eq); dd = max(dd, peak - eq)
    return dict(n=len(r), win=round(100 * len(wins) / len(r), 1), avg_r=round(sum(r) / len(r), 3), total_r=round(sum(r), 1),
                pf=round(gp / gl, 2) if gl else None, max_dd_r=round(dd, 1), avg_bars=round(sum(x['bars'] for x in rows) / len(rows), 1))


def random_baseline(trades, data, feats, seed=7):
    """Same tickers, same count, same side, same stop distance (in ATR) and same R target, but random entry days."""
    rnd = random.Random(seed)
    out = []
    for tr in trades:
        t = tr['t']; d, f = data[t], feats[t]
        n = len(d['C'])
        side = PLAYBOOKS[tr['pb']]['side']
        tgt_r = side * (tr['target'] - tr['entry']) / abs(tr['entry'] - tr['stop'])
        for _ in range(20):
            i = rnd.randrange(210, n - RULES['time_stop'] - 2)
            if f['A'][i]:
                break
        px = d['O'][i]; risk = tr['risk_atr'] * f['A'][i]
        stop, tgt = px - side * risk, px + side * tgt_r * risk
        ex, why = None, None
        for k in range(i, min(n, i + RULES['time_stop'] + 1)):
            if side == 1:
                if d['L'][k] <= stop: ex = stop; break
                if d['H'][k] >= tgt: ex = tgt; break
            else:
                if d['H'][k] >= stop: ex = stop; break
                if d['L'][k] <= tgt: ex = tgt; break
        if ex is None:
            ex = d['C'][min(n - 1, i + RULES['time_stop'])]
        gross = side * (ex - px) / risk
        out.append(dict(r_net=round(gross - (RULES['cost_pct'] / 100) * px / risk, 3), bars=0, exit_date=d['D'][min(n - 1, k)]))
    return out


def universe():
    return [t.strip() for t in open(os.path.join(ROOT, 'tickers.txt')) if t.strip() and not t.startswith('#') and t.strip() not in SKIP]


def spy_regime():
    d = load('SPY'); s = sma(d['C'], 200)
    return {d['D'][i]: (d['C'][i - 1] > s[i - 1]) if i and s[i - 1] else None for i in range(len(d['C']))}


def backtest():
    reg = spy_regime()
    data, feats, all_trades, missing = {}, {}, defaultdict(list), []
    for t in universe():
        d = load(t)
        if not d:
            missing.append(t); continue
        data[t], feats[t] = d, features(d)
        for pid in PLAYBOOKS:
            tr, _ = run_playbook(pid, t, d, feats[t], reg)
            all_trades[pid] += tr
    out = dict(generated=dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%dT%H:%MZ'), rules=RULES, risk=RISK, playbooks={}, missing=missing,
               tickers=len(data), note='Daily bars, weekly higher-timeframe structure from completed weeks. Net of '
                                         f"{RULES['cost_pct']}% round-trip costs. Stock trades; options are scored separately.")
    for pid, pb in PLAYBOOKS.items():
        tr = all_trades[pid]
        oos = [x for x in tr if x['entry_date'] >= RULES['oos_start']]
        ins = [x for x in tr if x['entry_date'] < RULES['oos_start']]
        rb = random_baseline(tr, data, feats)
        res = dict(pb, all=stats(tr), in_sample=stats(ins), out_of_sample=stats(oos), random=stats(rb),
                   forward=stats([x for x in tr if x['entry_date'] >= RULES['frozen']]),
                   spy_above_200=stats([x for x in tr if x['spy_up']]), spy_below_200=stats([x for x in tr if x['spy_up'] is False]),
                   exits={w: sum(1 for x in tr if x['why'].split(' (')[0] == w) for w in ('target', 'stop', 'time stop', 'gap through stop', 'gap through target')})
        o, r = res['out_of_sample'], res['random']
        res['verdict'] = verdict(res)
        res['funnel'] = dict(sorted(FUNNEL[pid].items(), key=lambda kv: -kv[1]))
        out['playbooks'][pid] = res
    json.dump(out, open(os.path.join(DATA, 'playbook_stats.json'), 'w'), indent=1)
    with open(os.path.join(DATA, 'playbook_trades.csv'), 'w', newline='') as fh:
        w = csv.writer(fh)
        w.writerow(['id', 'pb', 't', 'entry_date', 'exit_date', 'entry', 'stop', 'target', 'exit', 'why', 'r_net', 'bars', 'spy_up'])
        for pid in PLAYBOOKS:
            for x in all_trades[pid]:
                w.writerow([x[k] for k in ('id', 'pb', 't', 'entry_date', 'exit_date', 'entry', 'stop', 'target', 'exit', 'why', 'r_net', 'bars', 'spy_up')])
    return out


def verdict(res):
    """Deployment gate: positive expectancy after costs in BOTH halves, profit factor >= 1.2 out of sample,
    beats the random baseline, and at least 100 out-of-sample trades."""
    o, i, r = res['out_of_sample'], res['in_sample'], res['random']
    if not o.get('n'):
        return 'no trades'
    ok = (o['n'] >= 100 and o['avg_r'] > 0 and i.get('avg_r', -1) > 0 and (o['pf'] or 0) >= 1.2 and o['avg_r'] > r.get('avg_r', 0) + 0.05)
    if res['deploy'] == 'research' and not ok:
        return 'research only (failed the gate)'
    return 'passes the gate: eligible for paper trading' if ok else 'fails the gate: research only'


def live(tickers=None):
    reg = spy_regime()
    tickers = tickers or universe()
    out = dict(generated=dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%dT%H:%MZ'), setups=[])
    for t in tickers:
        d = load(t)
        if not d:
            continue
        f = features(d)
        for pid in PLAYBOOKS:
            _, lv = run_playbook(pid, t, d, f, reg)
            for s in lv:
                out['setups'].append(dict(id=s.id, pb=pid, name=s.pb['name'], deploy=s.pb['deploy'], t=t, state=s.state,
                                          stop=round(s.stop, 2) if s.stop else None, target=round(s.target, 2) if s.target else None,
                                          zone=[round(x, 2) for x in s.zone] if s.zone else None, log=s.log[-6:]))
    json.dump(out, open(os.path.join(DATA, 'playbook_live.json'), 'w'), indent=1)
    return out


if __name__ == '__main__':
    cmd = sys.argv[1] if len(sys.argv) > 1 else 'backtest'
    if cmd == 'backtest':
        res = backtest()
        for pid, p in res['playbooks'].items():
            print(pid, p['name'], '| all', p['all'], '\n   OOS', p['out_of_sample'], '\n   random', p['random'], '\n   ->', p['verdict'])
    elif cmd == 'live':
        res = live(sys.argv[2:] or None)
        for s in res['setups']:
            try:
                print(s['t'], s['pb'], s['state'], s['log'][-1]['reason'])
            except BrokenPipeError:
                break
