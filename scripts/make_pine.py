"""Generate the TradingView indicator (Pine Script v6) for Braxton's Market Desk.

python3 scripts/make_pine.py <tickers.json> <market.json> [options.json] > pine/market_desk.pine

The indicator computes its own live levels (moving averages, prior-day pivots, 20/55-day and 52-week
ranges, ATR expected move, trend state, RSI) and adds the desk's levels for each ticker, baked in at
generation time: plan entry zone / stop / targets, bull and bear lines, support / resistance, the desk's
call and its reason, and (when options.json exists) the options expected move and open-interest walls.
Alerts fire through alert() when price crosses any of them."""
import json, sys, datetime as dt

HOLDINGS = {"IREN", "NBIS", "NVDA", "OKLO", "GOOG", "ORCL"}

tk = json.load(open(sys.argv[1]))
mk = json.load(open(sys.argv[2]))
opt = {}
if len(sys.argv) > 3:
    try:
        opt = json.load(open(sys.argv[3])).get('tickers', {})
    except Exception:
        opt = {}


def num(x):
    try:
        return 'float(na)' if x is None else repr(round(float(x), 4))
    except (TypeError, ValueError):
        return 'float(na)'


def s(x):
    x = (x or '').replace('\\', '').replace('"', "'").replace('\n', ' ')
    if len(x) > 170:
        x = x[:170].rsplit(' ', 1)[0] + '…'
    return '"' + x + '"'


rows = []
for d in tk:
    t = d['t']; st = d.get('stance') or {}
    plan = (d.get('live') or []) + (d.get('watch') or [])
    p = plan[0] if plan else {}
    ent = st.get('entry') or [None, None]
    elo, ehi = (p.get('entry_lo'), p.get('entry_hi')) if p else (ent[0], ent[1])
    stop = p.get('stop') if p else st.get('stop')
    t1 = p.get('t1') if p else st.get('t1')
    t2 = p.get('t2') if p else st.get('t2')
    trig = p.get('trigger') if p else None
    if t1 is not None and t2 is not None and abs(t2 - t1) < 1e-9:
        t2 = None
    side = (p.get('side') if p else st.get('side')) or 'long'
    res = [r['price'] for r in (d.get('res') or [])][:2] + [None, None]
    sup = [r['price'] for r in (d.get('sup') or [])][:2] + [None, None]
    action = st.get('action') or ''
    if p:
        action = f"{action} · {p.get('setup', '')} ({p.get('status', '')})"
    why = st.get('why') or ''
    if t in HOLDINGS:
        action = 'HOLDING · ' + action
    taken = [x for x in (elo, ehi, stop, t1, t2, trig, d.get('bull_line'), d.get('bear_line')) if x]
    def fresh(v):
        return v if v and all(abs(v / x - 1) > 0.002 for x in taken) else None
    res = [fresh(res[0]), fresh(res[1])]
    sup = [fresh(sup[0]), fresh(sup[1])]
    o = opt.get(t, {})
    rows.append(f'    "{t}" => [{num(elo)}, {num(ehi)}, {num(stop)}, {num(t1)}, {num(t2)}, {num(trig)}, {num(d.get("bull_line"))}, '
                f'{num(d.get("bear_line"))}, {num(res[0])}, {num(res[1])}, {num(sup[0])}, {num(sup[1])}, '
                f'{num(o.get("call_wall"))}, {num(o.get("put_wall"))}, {num(o.get("em_hi"))}, {num(o.get("em_lo"))}, {num((o.get("gex") or {}).get("king_node"))}, '
                f'{"true" if side == "short" else "false"}, {s(action)}, {s(why)}, {s(o.get("note"))}]')

rd = mk.get('regime_detail') or {}
compass = f"{rd.get('action', '')} · quality {rd.get('quality', '')}"
ai = mk.get('ai') or {}
aitxt = f"AI basket: {ai.get('state', '')} {ai.get('score', '')}/7"
gen = dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%d %H:%M UTC')
asof = mk.get('asof', '')
NA = ', '.join(['float(na)'] * 17)

print(f'''//@version=6
// Market Desk levels for Braxton. Generated {gen} from the desk's {asof} close.
// Live levels (averages, pivots, ranges, ATR move, trend, RSI) update by themselves.
// Desk levels (plan zone, stop, targets, bull/bear lines, support/resistance, options walls) are baked in:
// paste the newest version from the repo (pine/market_desk.pine) when the desk says levels changed.
// Research only, not financial advice.
indicator("Market Desk Levels", shorttitle = "Desk", overlay = true, max_lines_count = 120, max_labels_count = 120, max_boxes_count = 10)

grpA = "Live levels"
showMA    = input.bool(true,  "20 / 50 / 200-day averages", group = grpA)
showPiv   = input.bool(true,  "Prior-day high / low and pivots", group = grpA)
showRng   = input.bool(true,  "20-day, 55-day and 52-week ranges", group = grpA)
showATR   = input.bool(true,  "ATR expected move for today", group = grpA)
grpB = "Desk levels"
showDesk  = input.bool(true,  "Plan zone, stop and targets", group = grpB)
showLines = input.bool(true,  "Bull / bear lines and support / resistance", group = grpB)
showOpt   = input.bool(true,  "Options walls and expected move", group = grpB)
showTable = input.bool(true,  "Notes table", group = grpB)
lblGap    = input.float(0.6, "Label spacing (x ATR)", step = 0.1, group = grpB)
colW      = input.int(14, "Label column width (bars)", minval = 4, maxval = 60, group = grpB)
showWhy   = input.bool(false, "Show the reasoning rows in the table", group = grpB)
lblSize   = input.string("Normal", "Label / table text size", options = ["Small", "Normal", "Large"], group = grpB)
tblPos    = input.string("Top right", "Table position", options = ["Top right", "Bottom right", "Top left", "Bottom left"], group = grpB)

// ---------- live daily levels (work on any chart timeframe) ----------
[d_sma20, d_sma50, d_sma200, d_ema21, d_sma50_10, d_rsi2, d_rsi14, d_atr] = request.security(syminfo.tickerid, "D",
     [ta.sma(close, 20), ta.sma(close, 50), ta.sma(close, 200), ta.ema(close, 21), ta.sma(close, 50)[10], ta.rsi(close, 2), ta.rsi(close, 14), ta.atr(14)],
     lookahead = barmerge.lookahead_off)
[pdh, pdl, pdc] = request.security(syminfo.tickerid, "D", [high[1], low[1], close[1]], lookahead = barmerge.lookahead_on)
[hi20, lo20, hi55, hi252, lo252] = request.security(syminfo.tickerid, "D",
     [ta.highest(high, 20)[1], ta.lowest(low, 20)[1], ta.highest(high, 55)[1], ta.highest(high, 252)[1], ta.lowest(low, 252)[1]],
     lookahead = barmerge.lookahead_on)
[spy_c, spy_200, spy_50, spy_50_10] = request.security("AMEX:SPY", "D", [close, ta.sma(close, 200), ta.sma(close, 50), ta.sma(close, 50)[10]], lookahead = barmerge.lookahead_off)

piv = (pdh + pdl + pdc) / 3
r1  = 2 * piv - pdl
s1  = 2 * piv - pdh
r2  = piv + (pdh - pdl)
s2  = piv - (pdh - pdl)

trendOf(c, m200, m50, m50ago) =>
    up = c > m200
    rising = m50 > m50ago
    up and rising ? "Uptrend" : (not up and not rising) ? "Downtrend" : "Transition"

trend    = trendOf(close, d_sma200, d_sma50, d_sma50_10)
mktTrend = trendOf(spy_c, spy_200, spy_50, spy_50_10)

// ---------- desk levels, baked per ticker ----------
// [entry_lo, entry_hi, stop, t1, t2, trigger, bull, bear, res1, res2, sup1, sup2, call_wall, put_wall, em_hi, em_lo, king_node, is_short, call, why, opt_note]
[eLo, eHi, stp, tg1, tg2, trig, bull, bear, res1, res2, sup1, sup2, cWall, pWall, emHi, emLo, kNode, isShort, deskCall, deskWhy, optNote] = switch syminfo.ticker
{chr(10).join(rows)}
    => [{NA}, false, "", "", ""]

// ---------- drawing ----------
txtSize = lblSize == "Small" ? size.small : lblSize == "Large" ? size.large : size.normal
var array<line>   dLines  = array.new<line>()
var array<float>  dPrices = array.new<float>()
var array<string> dTexts  = array.new<string>()
var array<color>  dCols   = array.new<color>()
var array<label>  dLabels = array.new<label>()
var box zoneBox = na
chartATR = ta.atr(14)

lvl(float p, string txt, color col, string sty) =>
    near = false
    for q in dPrices
        if math.abs(q - p) <= p * 0.0004
            near := true
    if not na(p) and not near
        dPrices.push(p)
        dTexts.push(txt + " " + str.tostring(p, format.mintick))
        dCols.push(col)
        st = sty == "dash" ? line.style_dashed : sty == "dot" ? line.style_dotted : line.style_solid
        dLines.push(line.new(bar_index - 1, p, bar_index, p, extend = extend.both, color = color.new(col, 25), style = st, width = 1))

// labels sorted by price and spread over up to 3 columns so close levels never sit on top of each other
placeLabels() =>
    if dPrices.size() > 0
        idx = dPrices.sort_indices(order.ascending)
        gap = lblGap * chartATR
        last = array.from(-1e18, -1e18, -1e18)
        for i in idx
            p = dPrices.get(i)
            c = 2
            for k = 0 to 2
                if p - last.get(k) >= gap
                    c := k
                    break
            last.set(c, p)
            dLabels.push(label.new(bar_index + 3 + c * colW, p, dTexts.get(i), style = label.style_label_left,
                 color = color.new(dCols.get(i), 10), textcolor = color.white, size = txtSize))

cBull = color.new(#14965a, 0)
cBear = color.new(#d0342c, 0)
cMA   = color.new(#7d8aa3, 0)
cPiv  = color.new(#b8860b, 0)
cOpt  = color.new(#8a5cf6, 0)

if barstate.islast
    for l in dLines
        line.delete(l)
    for b in dLabels
        label.delete(b)
    array.clear(dLines)
    array.clear(dLabels)
    array.clear(dPrices)
    array.clear(dTexts)
    array.clear(dCols)
    box.delete(zoneBox)
    if showLines
        lvl(bull, "Bull line", cBull, "solid")
        lvl(bear, "Bear line", cBear, "solid")
        lvl(res1, "Resistance", cBear, "dash")
        lvl(res2, "Resistance 2", cBear, "dot")
        lvl(sup1, "Support", cBull, "dash")
        lvl(sup2, "Support 2", cBull, "dot")
    if showDesk
        if not na(eLo) and not na(eHi)
            zoneBox := box.new(bar_index - 40, eHi, bar_index + 10, eLo, border_color = color.new(isShort ? cBear : cBull, 40),
                 bgcolor = color.new(isShort ? cBear : cBull, 82), extend = extend.right, text = isShort ? "Short zone" : "Entry zone",
                 text_color = color.white, text_size = txtSize, text_halign = text.align_left)
        lvl(trig, "Trigger (close)", color.new(#1d5fbf, 0), "dash")
        lvl(stp, "Stop", cBear, "solid")
        lvl(tg1, "Target 1", cBull, "dash")
        lvl(tg2, "Target 2", cBull, "solid")
    if showMA
        lvl(d_sma20, "20-day", cMA, "dot")
        lvl(d_sma50, "50-day", cMA, "dash")
        lvl(d_sma200, "200-day", cMA, "solid")
    if showPiv
        lvl(pdh, "Prior high", cPiv, "dot")
        lvl(pdl, "Prior low", cPiv, "dot")
        lvl(piv, "Pivot", cPiv, "dash")
        lvl(r1, "R1", cPiv, "dot")
        lvl(s1, "S1", cPiv, "dot")
    if showRng
        lvl(hi20, "20-day high", cMA, "dot")
        lvl(lo20, "20-day low", cMA, "dot")
        lvl(hi55, "55-day high", cMA, "dash")
        lvl(hi252, "52-wk high", cMA, "dot")
        lvl(lo252, "52-wk low", cMA, "dot")
    if showATR
        lvl(pdc + d_atr, "ATR move up", cMA, "dot")
        lvl(pdc - d_atr, "ATR move down", cMA, "dot")
    if showOpt
        lvl(kNode, "King node (GEX)", cOpt, "solid")
        lvl(cWall, "Call wall (OI)", cOpt, "dash")
        lvl(pWall, "Put wall (OI)", cOpt, "dash")
        lvl(emHi, "Options exp. move up", cOpt, "dot")
        lvl(emLo, "Options exp. move down", cOpt, "dot")

    placeLabels()

// ---------- notes table ----------
pos = tblPos == "Top right" ? position.top_right : tblPos == "Bottom right" ? position.bottom_right : tblPos == "Top left" ? position.top_left : position.bottom_left
var table tb = table.new(pos, 2, 8, bgcolor = color.new(chart.bg_color, 0), border_color = color.new(color.gray, 50), border_width = 1, frame_color = color.new(color.gray, 60), frame_width = 1)

cell(int r, string k, string v, color vc) =>
    table.cell(tb, 0, r, k, text_color = chart.fg_color, text_size = txtSize, text_halign = text.align_left)
    table.cell(tb, 1, r, v, text_color = vc, text_size = txtSize, text_halign = text.align_left)

pct(float a, float b) => na(a) or na(b) or b == 0 ? "–" : str.tostring(100 * (a / b - 1), "#.##") + "%"
tcol(string t) => t == "Uptrend" ? cBull : t == "Downtrend" ? cBear : cPiv

if showTable and barstate.islast
    cell(0, "Desk", "{compass.replace('"', "'")}", chart.fg_color)
    cell(1, syminfo.ticker, trend + " · " + pct(close, d_sma200) + " vs 200d · " + pct(close, d_sma50) + " vs 50d", tcol(trend))
    cell(2, "Call", deskCall == "" ? "Not in desk universe" : deskCall, chart.fg_color)
    cell(3, "Plan", na(stp) ? "–" : (isShort ? "Short " : "Long ") + (na(eLo) ? "" : str.tostring(eLo, format.mintick) + "–" + str.tostring(eHi, format.mintick)) + " · stop " + str.tostring(stp, format.mintick) + " · T1 " + str.tostring(tg1, format.mintick) + (na(tg2) ? "" : " · T2 " + str.tostring(tg2, format.mintick)), chart.fg_color)
    cell(4, "RSI / ATR", str.tostring(d_rsi2, "#") + " / " + str.tostring(d_rsi14, "#") + " · ATR " + str.tostring(100 * d_atr / close, "#.#") + "%", chart.fg_color)
    cell(5, "Options", optNote == "" ? "Waiting for feed" : optNote, cOpt)
    if showWhy
        cell(6, "Why", deskWhy, chart.fg_color)
        cell(7, "Market", "SPY " + mktTrend + " " + pct(spy_c, spy_200) + " vs 200d · {aitxt}", tcol(mktTrend))

// ---------- alerts: create one alert per chart with "Any alert() function call" ----------
crossedUp(float p) => not na(p) and close > p and close[1] <= p
crossedDn(float p) => not na(p) and close < p and close[1] >= p
fire(bool cond, string msg) =>
    if cond
        alert(syminfo.ticker + " " + str.tostring(close, format.mintick) + ": " + msg, alert.freq_once_per_bar)

fire(crossedUp(bull), "broke above the bull line " + str.tostring(bull, format.mintick))
fire(crossedDn(bear), "lost the bear line " + str.tostring(bear, format.mintick))
fire(not na(eLo) and close >= eLo and close <= eHi and not (close[1] >= eLo and close[1] <= eHi), (isShort ? "entered the short zone " : "entered the entry zone ") + str.tostring(eLo, format.mintick) + "–" + str.tostring(eHi, format.mintick))
fire(isShort ? crossedUp(stp) : crossedDn(stp), "STOP level crossed " + str.tostring(stp, format.mintick))
fire(isShort ? crossedDn(tg1) : crossedUp(tg1), "target 1 reached " + str.tostring(tg1, format.mintick))
fire(isShort ? crossedDn(tg2) : crossedUp(tg2), "target 2 reached " + str.tostring(tg2, format.mintick))
fire(crossedUp(trig), "through the trigger " + str.tostring(trig, format.mintick) + " (confirm on the close)")
fire(crossedUp(res1), "through resistance " + str.tostring(res1, format.mintick))
fire(crossedDn(sup1), "lost support " + str.tostring(sup1, format.mintick))
fire(crossedUp(d_sma20), "reclaimed the 20-day " + str.tostring(d_sma20, format.mintick))
fire(crossedDn(d_sma20), "lost the 20-day " + str.tostring(d_sma20, format.mintick))
fire(crossedUp(d_sma200), "reclaimed the 200-day " + str.tostring(d_sma200, format.mintick))
fire(crossedDn(d_sma200), "lost the 200-day " + str.tostring(d_sma200, format.mintick))
fire(crossedUp(pdh), "above the prior-day high " + str.tostring(pdh, format.mintick))
fire(crossedDn(pdl), "below the prior-day low " + str.tostring(pdl, format.mintick))
fire(crossedUp(kNode) or crossedDn(kNode), "crossed the king node " + str.tostring(kNode, format.mintick))
fire(crossedUp(cWall), "through the call wall " + str.tostring(cWall, format.mintick))
fire(crossedDn(pWall), "through the put wall " + str.tostring(pWall, format.mintick))
''')
