"""Generate "Desk Pro" (Pine Script v6): one clean indicator that combines the desk's levels, live
smart-money structure and a plain-English coach panel.

python3 scripts/make_desk_pro.py <tickers.json> <market.json> [options.json] > pine/desk_pro.pine

Design:
  - Clean mode shows only the few levels that matter now: the closest ones above and below price,
    ranked by importance (plan stop/trigger/targets first, then bull/bear lines, big averages, liquidity...).
  - Every label has a hover tooltip that explains what the level is and how it tends to play out.
  - The coach panel names the current situation, what it means, what to watch next and a tip.
"""
import json, sys, datetime as dt
HOLDINGS = {"IREN", "NBIS", "NVDA", "OKLO", "GOOG", "ORCL"}
SHARE = '--share' in sys.argv  # group version: no holdings flags, no options data (Tradier data is licensed to Braxton only)
sys.argv = [a for a in sys.argv if a != '--share']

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


def s(x, n=170):
    x = (x or '').replace('\\', '').replace('"', "'").replace('\n', ' ')
    if len(x) > n:
        x = x[:n].rsplit(' ', 1)[0] + '…'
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
    if t1 is not None and t2 is not None and abs(t2 - t1) < 1e-9:
        t2 = None
    trig = p.get('trigger') if p else None
    side = (p.get('side') if p else st.get('side')) or 'long'
    action = st.get('action') or ''
    if p:
        action = f"{action} · {p.get('setup', '')} ({p.get('status', '')})"
    hold = 'true' if (t in HOLDINGS and not SHARE) else 'false'
    o = {} if SHARE else opt.get(t, {})
    rows.append(f'    "{t}" => [{num(elo)}, {num(ehi)}, {num(stop)}, {num(t1)}, {num(t2)}, {num(trig)}, {num(d.get("bull_line"))}, '
                f'{num(d.get("bear_line"))}, {num(o.get("call_wall"))}, {num(o.get("put_wall"))}, {num(o.get("em_hi"))}, {num(o.get("em_lo"))}, '
                f'{num((o.get("gex") or {}).get("king_node"))}, {"true" if side == "short" else "false"}, {hold}, {s(action, 80)}, {s(st.get("why"))}, {s(o.get("note"), 120)}]')

rd = mk.get('regime_detail') or {}
quality = rd.get('quality', '') or ''
action = (rd.get('action', '') or '').replace('"', "'")
ai = mk.get('ai') or {}
gen = dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%d %H:%M UTC')
asof = mk.get('asof', '')
NA = ', '.join(['float(na)'] * 13)

TEMPLATE = r'''//@version=6
// Desk Pro: the desk's levels + live smart-money structure + a plain-English coach, in one clean indicator.
// Generated __GEN__ from the desk's __ASOF__ close. Hover any label for what it means and how it tends to play out.
// Clean mode shows only the levels that matter now; Full mode shows everything. Research only, not financial advice.
indicator("Desk Pro", overlay = true, max_lines_count = 200, max_labels_count = 200, max_boxes_count = 60, max_bars_back = 1000)

// ---------------- settings ----------------
gA = "View"
layout   = input.string("Desktop", "Layout", options = ["Desktop", "Phone"], group = "View", tooltip = "Phone: fewer levels, smaller text, a short coach panel with wrapped lines. Use it in the TradingView phone app.")
mode     = input.string("Clean", "Mode", options = ["Clean", "Full"], group = gA, tooltip = "Clean: only the closest, most important levels above and below price. Full: every level within range.")
perSide  = input.int(3, "Levels above / below (Clean)", minval = 1, maxval = 8, group = gA)
rangeATR = input.float(4.0, "Only show levels within (x daily ATR)", step = 0.5, group = gA)
txtOpt   = input.string("Normal", "Text size", options = ["Small", "Normal", "Large"], group = gA)
offX     = input.int(4, "Labels: bars right of price", minval = 1, maxval = 80, group = gA, tooltip = "Tip: Chart settings > Canvas/Scales > Right margin ~40 bars gives the labels room.")
colW     = input.int(16, "Label column width (bars)", minval = 4, maxval = 60, group = gA)
gB = "Layers"
showZones  = input.bool(true, "Nearest demand / supply zone", group = gB)
showMarks  = input.bool(true, "Recent BOS / CHoCH / sweeps", group = gB)
keepMarks  = input.int(2, "Recent marks kept", minval = 0, maxval = 10, group = gB)
showCoach  = input.bool(true, "Coach panel", group = gB)
coachPos   = input.string("Bottom right", "Coach position", options = ["Top right", "Bottom right", "Top left", "Bottom left"], group = gB)
gC = "Structure"
swingLen = input.int(5, "Swing length", minval = 2, maxval = 20, group = gC, tooltip = "Bars on each side of a swing high/low. Swing trading: use the 1H/4H/1D chart.")
intLen   = input.int(2, "Internal swing length", minval = 1, maxval = 5, group = gC)
fvgMin   = input.float(0.25, "Minimum FVG (x ATR)", step = 0.05, group = gC)
vpBars   = input.int(120, "Volume profile bars", minval = 20, maxval = 500, group = gC)
armBars  = input.int(20, "Setup expires if no retest within (bars)", minval = 3, maxval = 200, group = gC)
allowShort = input.bool(false, "Research: arm short setups", group = gC, tooltip = "Off by default: the bearish sweep → CHoCH → FVG sequence lost money in testing. Turn on only to study it.")

phone = layout == "Phone"
txt = phone ? size.small : txtOpt == "Small" ? size.small : txtOpt == "Large" ? size.large : size.normal
nSide = phone ? math.min(perSide, 2) : perSide
xOff = phone ? 2 : offX
cW = phone ? 10 : colW

// wrap long text onto several lines for the phone layout
wrap(string s, int w) =>
    string out = ""
    string cur = ""
    array<string> words = str.split(s, " ")
    for word in words
        if str.length(cur) + str.length(word) + 1 > w and str.length(cur) > 0
            out := out + cur + "\n"
            cur := word
        else
            cur := cur == "" ? word : cur + " " + word
    out + cur
cUp  = #14965a
cDn  = #d0342c
cBlu = #2f7ff5
cOrg = #e8890c
cGry = #7d8aa3
cGld = #b8860b
cPur = #8a5cf6
cWht = #ffffff

// ---------------- daily data ----------------
[d20, d50, d200, d50ago, dRsi2, dRsi14, dAtr] = request.security(syminfo.tickerid, "D",
     [ta.sma(close, 20), ta.sma(close, 50), ta.sma(close, 200), ta.sma(close, 50)[10], ta.rsi(close, 2), ta.rsi(close, 14), ta.atr(14)], lookahead = barmerge.lookahead_off)
[pdh, pdl, pdc] = request.security(syminfo.tickerid, "D", [high[1], low[1], close[1]], lookahead = barmerge.lookahead_on)
[hi55, hi252, lo252] = request.security(syminfo.tickerid, "D", [ta.highest(high, 55)[1], ta.highest(high, 252)[1], ta.lowest(low, 252)[1]], lookahead = barmerge.lookahead_on)
[spyC, spy200] = request.security("AMEX:SPY", "D", [close, ta.sma(close, 200)], lookahead = barmerge.lookahead_off)
piv = (pdh + pdl + pdc) / 3
r1 = 2 * piv - pdl
s1 = 2 * piv - pdh
upD = close > d200
rising = d50 > d50ago
dTrend = upD and rising ? "Uptrend" : (not upD and not rising) ? "Downtrend" : "Transition"

// ---------------- desk levels (baked __ASOF__) ----------------
// [entry_lo, entry_hi, stop, t1, t2, trigger, bull, bear, call_wall, put_wall, em_hi, em_lo, king, is_short, holding, call, why, opt_note]
[eLo, eHi, stp, tg1, tg2, trig, bull, bear, cWall, pWall, emHi, emLo, king, isShort, holding, deskCall, deskWhy, optNote] = switch syminfo.ticker
__ROWS__
    => [__NA__, false, false, "", "", ""]
deskQ = "__QUALITY__"
deskAct = "__ACTION__"

// ---------------- live structure (chart timeframe) ----------------
atr = ta.atr(14)
ph = ta.pivothigh(high, swingLen, swingLen)
pl = ta.pivotlow(low, swingLen, swingLen)
iph = ta.pivothigh(high, intLen, intLen)
ipl = ta.pivotlow(low, intLen, intLen)

type Zone
    int   dir
    float top
    float bot
    int   born
    bool  ob = false

var array<float> bslPx = array.new<float>()
var array<float> sslPx = array.new<float>()
var array<Zone> zones = array.new<Zone>()
var array<label> marks = array.new<label>()
var array<line>  markLines = array.new<line>()
var float lastH = na
var int lastHi = na
var bool hBroken = true
var float lastL = na
var int lastLi = na
var bool lBroken = true
var int trend = 0
var string lastBreak = "–"
var int lastBreakBar = na
var float intH = na
var float intL = na
var int sweepLowBar = na
var float sweepLowPx = na
var int sweepHighBar = na
var float sweepHighPx = na
var int armed = 0
var float armStop = na
var float armEntry = na
// setup lifecycle: each armed setup gets an ID; its retest alert fires once; it ends on fill outcome, invalidation, target-before-entry or expiry
var int setupId = 0
var int armBar = na
var bool retestHit = false

if not na(iph)
    intH := iph
if not na(ipl)
    intL := ipl

addMark(int x, float y, string t, color c, bool up, string tip) =>
    if showMarks and keepMarks > 0
        marks.push(label.new(x, y, t, style = up ? label.style_label_up : label.style_label_down, color = c, textcolor = cWht, size = size.small, tooltip = tip))
        while marks.size() > keepMarks * 2
            label.delete(marks.shift())

if not na(ph)
    lastH := ph
    lastHi := bar_index - swingLen
    hBroken := false
    bslPx.push(ph)
    if bslPx.size() > 12
        bslPx.shift()
if not na(pl)
    lastL := pl
    lastLi := bar_index - swingLen
    lBroken := false
    sslPx.push(pl)
    if sslPx.size() > 12
        sslPx.shift()

// liquidity: taken on a close through, swept on a wick through that closes back
if bslPx.size() > 0
    for k = bslPx.size() - 1 to 0
        float p = bslPx.get(k)
        if close > p
            bslPx.remove(k)
        else if high > p
            addMark(bar_index, high, "✕ BSL", cBlu, false, "Buy-side liquidity swept at " + str.tostring(p, format.mintick) + ": price ran the stops above a swing high and closed back below. Often a trap for breakout buyers; if structure then breaks down (CHoCH), a short setup can arm.")
            sweepHighBar := bar_index
            sweepHighPx := high
            alert(syminfo.ticker + ": buy-side liquidity swept " + str.tostring(p, format.mintick), alert.freq_once_per_bar_close)
            bslPx.remove(k)
if sslPx.size() > 0
    for k = sslPx.size() - 1 to 0
        float p = sslPx.get(k)
        if close < p
            sslPx.remove(k)
        else if low < p
            addMark(bar_index, low, "✕ SSL", cOrg, true, "Sell-side liquidity swept at " + str.tostring(p, format.mintick) + ": price ran the stops below a swing low and closed back above. If a bullish CHoCH follows within ~10 bars, the tested long setup arms (40% hit 2R vs 29% random on daily data).")
            sweepLowBar := bar_index
            sweepLowPx := low
            alert(syminfo.ticker + ": sell-side liquidity swept " + str.tostring(p, format.mintick), alert.freq_once_per_bar_close)
            sslPx.remove(k)

if not na(lastH) and not hBroken and close > lastH
    string kind = trend == 1 ? "BOS" : "CHoCH"
    if showMarks and keepMarks > 0
        markLines.push(line.new(lastHi, lastH, bar_index, lastH, color = color.new(cUp, 30), style = line.style_dashed))
        while markLines.size() > keepMarks
            line.delete(markLines.shift())
    addMark(bar_index, lastH, kind + " ↑", cUp, false, kind == "BOS" ? "Break of structure up: price closed above the last swing high, so the uptrend continues. Pullbacks into demand are where buyers have defended." : "Change of character up: price closed above the last swing high while the trend was down, the first sign the trend is flipping up.")
    // order block = last down-close candle at/before the leg's lowest low
    int span = math.min(bar_index - (na(lastLi) ? bar_index - 20 : lastLi), 300)
    int lowK = 0
    for k = 0 to span
        if low[k] < low[lowK]
            lowK := k
    int obK = lowK
    for k = lowK to math.min(lowK + 10, 499)
        if close[k] < open[k]
            obK := k
            break
    zones.push(Zone.new(1, high[obK], low[obK], bar_index - obK, true))
    if kind == "CHoCH" and not na(sweepLowBar) and bar_index - sweepLowBar <= 10
        setupId += 1
        armed := 1
        armBar := bar_index
        retestHit := false
        armStop := sweepLowPx - 0.1 * atr
        armEntry := na
        alert(syminfo.ticker + " #" + str.tostring(setupId) + ": LONG setup armed (sell-side sweep → CHoCH up). Watch the bull FVG retest; stop " + str.tostring(armStop, format.mintick), alert.freq_once_per_bar_close)
    alert(syminfo.ticker + ": " + kind + " up through " + str.tostring(lastH, format.mintick), alert.freq_once_per_bar_close)
    lastBreak := kind + " ↑ " + str.tostring(lastH, format.mintick)
    lastBreakBar := bar_index
    trend := 1
    hBroken := true

if not na(lastL) and not lBroken and close < lastL
    string kind = trend == -1 ? "BOS" : "CHoCH"
    if showMarks and keepMarks > 0
        markLines.push(line.new(lastLi, lastL, bar_index, lastL, color = color.new(cDn, 30), style = line.style_dashed))
        while markLines.size() > keepMarks
            line.delete(markLines.shift())
    addMark(bar_index, lastL, kind + " ↓", cDn, true, kind == "BOS" ? "Break of structure down: price closed below the last swing low, so the downtrend continues. Rallies into supply are where sellers have defended." : "Change of character down: price closed below the last swing low while the trend was up, the first sign the trend is flipping down.")
    int span = math.min(bar_index - (na(lastHi) ? bar_index - 20 : lastHi), 300)
    int hiK = 0
    for k = 0 to span
        if high[k] > high[hiK]
            hiK := k
    int obK = hiK
    for k = hiK to math.min(hiK + 10, 499)
        if close[k] > open[k]
            obK := k
            break
    zones.push(Zone.new(-1, high[obK], low[obK], bar_index - obK, true))
    if allowShort and kind == "CHoCH" and not na(sweepHighBar) and bar_index - sweepHighBar <= 10
        setupId += 1
        armed := -1
        armBar := bar_index
        retestHit := false
        armStop := sweepHighPx + 0.1 * atr
        armEntry := na
        alert(syminfo.ticker + " #" + str.tostring(setupId) + ": SHORT setup armed (research) (buy-side sweep → CHoCH down). Watch the bear FVG retest; stop " + str.tostring(armStop, format.mintick), alert.freq_once_per_bar_close)
    alert(syminfo.ticker + ": " + kind + " down through " + str.tostring(lastL, format.mintick), alert.freq_once_per_bar_close)
    lastBreak := kind + " ↓ " + str.tostring(lastL, format.mintick)
    lastBreakBar := bar_index
    trend := -1
    lBroken := true

// fair value gaps
if bar_index > 2
    if low > high[2] and (low - high[2]) >= fvgMin * atr
        zones.push(Zone.new(1, low, high[2], bar_index - 2, false))
    if high < low[2] and (low[2] - high) >= fvgMin * atr
        zones.push(Zone.new(-1, low[2], high, bar_index - 2, false))
if zones.size() > 0
    for k = zones.size() - 1 to 0
        Zone z = zones.get(k)
        if bar_index > z.born + 2
            if z.dir == 1
                if (z.ob and close < z.bot) or (not z.ob and low <= z.bot)
                    zones.remove(k)
                else if not z.ob and low < z.top
                    z.top := low
            else
                if (z.ob and close > z.top) or (not z.ob and high >= z.top)
                    zones.remove(k)
                else if not z.ob and high > z.bot
                    z.bot := high
    while zones.size() > 60
        zones.shift()

// armed setup: entry at the newest FVG edge in its direction. Ends once: stop or 2R after the retest,
// invalidation (close through the stop), target reached before any retest, or no retest within armBars.
if armed != 0 and bar_index > armBar
    string sid = syminfo.ticker + " #" + str.tostring(setupId)
    if na(armEntry) and zones.size() > 0
        for k = zones.size() - 1 to 0
            Zone z = zones.get(k)
            if z.dir == armed and not z.ob
                armEntry := armed == 1 ? z.top : z.bot
                break
    float tgt = na(armEntry) ? na : armEntry + armed * 2 * math.abs(armEntry - armStop)
    string endWhy = ""
    if (armed == 1 and close < armStop) or (armed == -1 and close > armStop)
        endWhy := retestHit ? "stopped out" : "invalidated before entry (closed through the stop)"
    else if not na(tgt) and ((armed == 1 and high >= tgt) or (armed == -1 and low <= tgt))
        endWhy := retestHit ? "2R target reached" : "cancelled: target reached before any retest (no chase)"
    else if not retestHit and not na(armEntry) and ((armed == 1 and low <= armEntry) or (armed == -1 and high >= armEntry))
        retestHit := true
        alert(sid + ": setup retest at " + str.tostring(armEntry, format.mintick) + " · stop " + str.tostring(armStop, format.mintick) + " · 2R " + str.tostring(tgt, format.mintick), alert.freq_once_per_bar_close)
    else if not retestHit and bar_index - armBar > armBars
        endWhy := "expired: no retest within " + str.tostring(armBars) + " bars"
    if endWhy != ""
        alert(sid + ": setup ended, " + endWhy, alert.freq_once_per_bar_close)
        armed := 0
        armEntry := na
        retestHit := false

// ---------------- level registry (last bar) ----------------
var array<float>  Lp = array.new<float>()
var array<string> Ln = array.new<string>()
var array<color>  Lc = array.new<color>()
var array<int>    Lr = array.new<int>()
var array<string> Lt = array.new<string>()
var array<line>   drawnL = array.new<line>()
var array<label>  drawnT = array.new<label>()
var array<box>    drawnB = array.new<box>()

reg(float p, string name, color c, int rank, string tip) =>
    if not na(p)
        bool dup = false
        for q in Lp
            if math.abs(q - p) <= p * 0.0005
                dup := true
        if not dup
            Lp.push(p)
            Ln.push(name)
            Lc.push(c)
            Lr.push(rank)
            Lt.push(tip)

f(float p) => na(p) ? "–" : str.tostring(p, format.mintick)
pc(float a, float b) => na(a) or na(b) or b == 0 ? "–" : str.tostring(100 * (a / b - 1), "#.#") + "%"

var table coach = table.new(coachPos == "Top right" ? position.top_right : coachPos == "Bottom right" ? position.bottom_right : coachPos == "Top left" ? position.top_left : position.bottom_left,
     2, 8, bgcolor = color.new(chart.bg_color, 0), border_color = color.new(color.gray, 55), border_width = 1, frame_color = color.new(color.gray, 40), frame_width = 1)
crow(int r, string k, string v, color c) =>
    table.cell(coach, 0, r, k, text_color = cGry, text_size = txt, text_halign = text.align_left)
    table.cell(coach, 1, r, v, text_color = c, text_size = txt, text_halign = text.align_left)

if barstate.islast
    for l in drawnL
        line.delete(l)
    for t in drawnT
        label.delete(t)
    for b in drawnB
        box.delete(b)
    drawnL.clear()
    drawnT.clear()
    drawnB.clear()
    Lp.clear()
    Ln.clear()
    Lc.clear()
    Lr.clear()
    Lt.clear()

    // volume profile
    int nb = math.min(vpBars, bar_index)
    float vTop = high
    float vBot = low
    for k = 0 to nb - 1
        vTop := math.max(vTop, high[k])
        vBot := math.min(vBot, low[k])
    int rowsN = 40
    float step = (vTop - vBot) / rowsN
    float poc = na
    float vah = na
    float val = na
    if step > 0
        array<float> vol = array.new<float>(rowsN, 0.0)
        for k = 0 to nb - 1
            int a = math.max(0, math.min(rowsN - 1, int((low[k] - vBot) / step)))
            int b = math.max(0, math.min(rowsN - 1, int((high[k] - vBot) / step)))
            for j = a to b
                vol.set(j, vol.get(j) + nz(volume[k]) / (b - a + 1))
        int pi = vol.indexof(vol.max())
        poc := vBot + (pi + 0.5) * step
        float tot = vol.sum()
        float acc = vol.get(pi)
        int u = pi
        int d = pi
        while acc < 0.7 * tot and (u < rowsN - 1 or d > 0)
            float vu = u < rowsN - 1 ? vol.get(u + 1) : -1.0
            float vd = d > 0 ? vol.get(d - 1) : -1.0
            if vu >= vd
                u += 1
                acc += vu
            else
                d -= 1
                acc += vd
        vah := vBot + (u + 1) * step
        val := vBot + d * step

    // nearest liquidity pools
    float nB = na
    float nS = na
    for p in bslPx
        if p > close and (na(nB) or p < nB)
            nB := p
    for p in sslPx
        if p < close and (na(nS) or p > nS)
            nS := p

    // nearest demand below / supply above
    Zone dz = na
    Zone sz = na
    for z in zones
        if z.dir == 1 and z.top < close and (na(dz) or z.top > dz.top)
            dz := z
        if z.dir == -1 and z.bot > close and (na(sz) or z.bot < sz.bot)
            sz := z

    // register levels: rank 100 = most important
    string side = isShort ? "short" : "long"
    reg(stp, "Stop", cDn, 100, "STOP " + f(stp) + ": where the desk's " + side + " plan is wrong. Per the plan, a daily close beyond it means exit. Don't move it further away.")
    reg(trig, "Trigger", cBlu, 96, "TRIGGER " + f(trig) + ": the setup only counts on a DAILY CLOSE through this level. Intraday pokes that close back below are noise.")
    reg(eHi, isShort ? "Short zone top" : "Entry zone top", isShort ? cDn : cUp, 92, "Plan zone " + f(eLo) + "–" + f(eHi) + ": where the desk's " + side + " entry sits. Best fills come from patience at the zone, not chasing.")
    reg(eLo, isShort ? "Short zone bottom" : "Entry zone bottom", isShort ? cDn : cUp, 91, "Plan zone " + f(eLo) + "–" + f(eHi) + ": where the desk's " + side + " entry sits.")
    reg(tg1, "Target 1", cUp, 88, "TARGET 1 " + f(tg1) + ": first profit level. Common practice: take part here and move the stop to breakeven.")
    reg(tg2, "Target 2", cUp, 84, "TARGET 2 " + f(tg2) + ": full target for the plan.")
    reg(bull, "Bull line", cUp, 80, "BULL LINE " + f(bull) + ": the desk's line in the sand. A daily close above it turns this stock's picture bullish. Below it, rallies tend to stall under it.")
    reg(bear, "Bear line", cDn, 79, "BEAR LINE " + f(bear) + ": a daily close below it turns the picture bearish and opens the next leg down.")
    reg(king, "King node", cPur, 76, "KING NODE " + f(king) + ": the strike with the largest options gamma exposure. Positive gamma tends to pin price near it; negative gamma tends to speed moves up through it.")
    reg(d200, "200-day", cGry, 74, "200-DAY " + f(d200) + ": the long-term trend line. Above it = long-term uptrend. Reclaims and losses of it often decide the next month.")
    reg(d50, "50-day", cGry, 70, "50-DAY " + f(d50) + ": the medium-term trend. In downtrends it is often where bounces stall; in uptrends where dips get bought.")
    reg(nB, "Buy-side liquidity", cBlu, 66, "BUY-SIDE LIQUIDITY " + f(nB) + ": an untaken swing high where stop orders sit. In bullish structure price tends to reach for it; a wick through that closes back below is a sweep (possible trap).")
    reg(nS, "Sell-side liquidity", cOrg, 66, "SELL-SIDE LIQUIDITY " + f(nS) + ": an untaken swing low where stop orders sit. In bearish structure price tends to reach for it; a sweep below that snaps back is the first step of the tested long setup.")
    reg(intH, "Flip up", cUp, 64, "SHORT-TERM FLIP UP " + f(intH) + ": a close above this last minor high flips short-term structure up. Often the first sign a pullback is over.")
    reg(intL, "Flip down", cDn, 63, "SHORT-TERM FLIP DOWN " + f(intL) + ": a close below this last minor low flips short-term structure down.")
    reg(pdh, "Prior high", cGld, 60, "YESTERDAY'S HIGH " + f(pdh) + ": holding above it intraday shows strength; failing back below it is a warning.")
    reg(pdl, "Prior low", cGld, 59, "YESTERDAY'S LOW " + f(pdl) + ": losing it intraday shows weakness; a reclaim after a dip under it is a common bounce signal.")
    reg(d20, "20-day", cGry, 58, "20-DAY " + f(d20) + ": the short-term trend. The first line a bounce needs to reclaim and hold.")
    reg(poc, "POC", cPur, 54, "POC " + f(poc) + ": the price with the most volume over the last " + str.tostring(nb) + " bars. Price tends to gravitate back to it and react around it.")
    reg(cWall, "Call wall", cPur, 52, "CALL WALL " + f(cWall) + ": the strike with the most call open interest above price. Often acts as a ceiling into expiration.")
    reg(pWall, "Put wall", cPur, 52, "PUT WALL " + f(pWall) + ": the strike with the most put open interest below price. Often acts as a floor into expiration.")
    if mode == "Full"
        reg(vah, "VAH", cPur, 40, "VALUE AREA HIGH " + f(vah) + ": top of the zone where 70% of volume traded.")
        reg(val, "VAL", cPur, 40, "VALUE AREA LOW " + f(val) + ": bottom of the zone where 70% of volume traded.")
        reg(piv, "Pivot", cGld, 35, "DAILY PIVOT " + f(piv) + ": above it the day leans up, below it leans down.")
        reg(r1, "R1", cGld, 33, "R1 " + f(r1) + ": first floor-trader resistance for today.")
        reg(s1, "S1", cGld, 33, "S1 " + f(s1) + ": first floor-trader support for today.")
        reg(hi55, "55-day high", cGry, 30, "55-DAY HIGH " + f(hi55) + ": a daily close above it is the desk's breakout signal.")
        reg(emHi, "Exp. move ↑", cPur, 28, "OPTIONS EXPECTED MOVE (upper) " + f(emHi) + ": price stays inside this range about two-thirds of the time by expiry.")
        reg(emLo, "Exp. move ↓", cPur, 28, "OPTIONS EXPECTED MOVE (lower) " + f(emLo))
        reg(hi252, "52-wk high", cGry, 20, "52-WEEK HIGH " + f(hi252))
        reg(lo252, "52-wk low", cGry, 20, "52-WEEK LOW " + f(lo252))
        reg(pdc + dAtr, "ATR ↑", cGry, 10, "Yesterday's close + one average daily range. Beyond it is an unusually big day.")
        reg(pdc - dAtr, "ATR ↓", cGry, 10, "Yesterday's close − one average daily range.")

    // pick: Clean = top N by importance on each side within range; Full = everything within range
    float lim = rangeATR * dAtr
    int n = Lp.size()
    array<int> picks = array.new<int>()
    for sideSign = 0 to 1
        array<int> ids = array.new<int>()
        array<float> score = array.new<float>()
        for i = 0 to math.max(n - 1, 0)
            if n == 0
                break
            float p = Lp.get(i)
            bool isAbove = p >= close
            if (sideSign == 0) == isAbove and math.abs(p - close) <= lim
                ids.push(i)
                score.push(Lr.get(i) - 10 * math.abs(p - close) / dAtr)
        if ids.size() > 0
            array<int> ord = score.sort_indices(order.descending)
            int take = mode == "Full" ? ids.size() : math.min(nSide, ids.size())
            for j = 0 to take - 1
                picks.push(ids.get(ord.get(j)))
    // always keep the plan stop and trigger if they exist and are within range
    for i = 0 to math.max(n - 1, 0)
        if n == 0
            break
        if (Ln.get(i) == "Stop" or Ln.get(i) == "Trigger") and math.abs(Lp.get(i) - close) <= lim and not picks.includes(i)
            picks.push(i)

    // draw: short lines near price, labels sorted by price in up to 3 columns so nothing overlaps
    array<float> pp = array.new<float>()
    for i in picks
        pp.push(Lp.get(i))
    array<int> byPx = pp.sort_indices(order.ascending)
    array<float> lastCol = array.from(-1e18, -1e18, -1e18)
    float gap = 0.55 * atr
    for j in byPx
        int i = picks.get(j)
        float p = Lp.get(i)
        int c = 2
        for k = 0 to 2
            if p - lastCol.get(k) >= gap
                c := k
                break
        lastCol.set(c, p)
        color col = Lc.get(i)
        drawnL.push(line.new(bar_index - 60, p, bar_index + xOff + c * cW, p, color = color.new(col, 30), style = line.style_dashed, width = 1))
        drawnT.push(label.new(bar_index + xOff + c * cW, p, Ln.get(i) + "  " + f(p), style = label.style_label_left, color = color.new(col, 5),
             textcolor = cWht, size = txt, tooltip = Lt.get(i)))

    // nearest demand / supply zones, drawn only near price
    float dzTop = na
    float dzBot = na
    float szTop = na
    float szBot = na
    if not na(dz)
        dzTop := dz.top
        dzBot := dz.bot
    if not na(sz)
        szTop := sz.top
        szBot := sz.bot
    if showZones
        if not na(dz) and close - dz.top <= lim
            drawnB.push(box.new(math.max(dz.born, bar_index - 80), dz.top, bar_index + xOff, dz.bot, border_color = color.new(cUp, 40), bgcolor = color.new(cUp, 82)))
            drawnT.push(label.new(math.max(dz.born, bar_index - 80), dz.bot, "Demand · " + (dz.ob ? "OB" : "FVG"), style = label.style_label_upper_left, color = color.new(cUp, 100), textcolor = cUp, size = size.small,
                 tooltip = "DEMAND " + f(dz.bot) + "–" + f(dz.top) + " (" + (dz.ob ? "order block" : "fair value gap") + "): the nearest zone below where buyers stepped in hard. Pullbacks often react here. On its own it tested no better than random; it matters most after a sell-side sweep and a CHoCH up."))
        if not na(sz) and sz.bot - close <= lim
            drawnB.push(box.new(math.max(sz.born, bar_index - 80), sz.top, bar_index + xOff, sz.bot, border_color = color.new(cDn, 40), bgcolor = color.new(cDn, 82)))
            drawnT.push(label.new(math.max(sz.born, bar_index - 80), sz.top, "Supply · " + (sz.ob ? "OB" : "FVG"), style = label.style_label_lower_left, color = color.new(cDn, 100), textcolor = cDn, size = size.small,
                 tooltip = "SUPPLY " + f(sz.bot) + "–" + f(sz.top) + " (" + (sz.ob ? "order block" : "fair value gap") + "): the nearest zone above where sellers pushed price down fast. Rallies often stall here, especially in bearish structure."))
        if armed != 0 and not na(armEntry)
            float tgt = armEntry + armed * 2 * math.abs(armEntry - armStop)
            drawnL.push(line.new(bar_index - 10, armEntry, bar_index + xOff, armEntry, color = cWht, width = 2))
            drawnL.push(line.new(bar_index - 10, armStop, bar_index + xOff, armStop, color = cDn, width = 2))
            drawnL.push(line.new(bar_index - 10, tgt, bar_index + xOff, tgt, color = cUp, width = 2))
            drawnT.push(label.new(bar_index - 10, armEntry, armed == 1 ? "LONG setup: retest" : "SHORT setup: retest", style = label.style_label_right, color = color.new(color.gray, 0), textcolor = cWht, size = txt,
                 tooltip = "Tested pattern: liquidity sweep → CHoCH → FVG retest. Entry " + f(armEntry) + ", stop " + f(armStop) + ", 2R target " + f(tgt) + ". On daily data the long version hit 2R 40% of the time (random 29%); the short version beat random but still lost money."))

    // ---------------- coach ----------------
    float eq = na
    if trend == 1 and not na(lastLi)
        float hi = high
        for k = 0 to math.min(bar_index - lastLi, 999)
            hi := math.max(hi, high[k])
        eq := (hi + lastL) / 2
    else if not na(lastHi)
        float lo = low
        for k = 0 to math.min(bar_index - lastHi, 999)
            lo := math.min(lo, low[k])
        eq := (lastH + lo) / 2
    bool prem = not na(eq) and close > eq
    color qc = deskQ == "Green" ? cUp : deskQ == "Yellow" ? cGld : cDn
    string sit = ""
    string means = ""
    string watch = ""
    string tip = ""
    color sc = chart.fg_color
    bool brokeStop = not na(stp) and ((not isShort and close < stp) or (isShort and close > stp))
    bool nearTrig = not na(trig) and math.abs(close - trig) <= 0.6 * dAtr
    bool inSupply = not na(szBot) and szBot - close <= 0.5 * atr
    bool nearRes = (not na(bull) and bull > close and bull - close <= 0.6 * dAtr) or (not na(d50) and d50 > close and d50 - close <= 0.4 * dAtr and dTrend == "Downtrend")
    bool turning = trend == -1 and not na(intH) and close > intH
    if brokeStop
        sit := "Plan broken"
        sc := cDn
        means := "Price is past the plan's stop (" + f(stp) + "). The reason for the trade is gone."
        watch := "A daily close beyond the stop confirms it; a close back inside means it was only a wick."
        tip := "Exits are part of the plan, not a failure. The next setup starts from a fresh read."
    else if armed == 1
        sit := "Clean buy setup armed"
        sc := cUp
        means := "Sell-side liquidity was swept, then structure flipped up (CHoCH). This is the one SMC pattern that beat random in testing."
        watch := "A pullback to the entry line " + f(armEntry) + ". Stop " + f(armStop) + "; 2R target above."
        tip := "Don't chase the first push. The edge is in the retest; no retest, no trade."
    else if armed == -1
        sit := "Short setup armed"
        sc := cDn
        means := "Buy-side liquidity was swept, then structure flipped down. It beat random in testing, but shorts still lost money overall."
        watch := "A rally back to the entry line " + f(armEntry) + ", stop " + f(armStop) + "."
        tip := "Treat short setups as a warning for longs more than as a trade."
    else if nearTrig
        sit := "Breakout trigger in play"
        sc := cBlu
        means := "Price is right at the plan's trigger " + f(trig) + ". The setup only counts on a daily close through it."
        watch := "The last hour: is it holding beyond " + f(trig) + " into the close?"
        tip := "Most fake breakouts happen intraday. Let the close decide."
    else if (trend == -1 or dTrend == "Downtrend") and (inSupply or nearRes)
        sit := "Bounce into a wall"
        sc := cDn
        means := "A downtrend stock is rallying into " + (inSupply ? "supply " + f(szBot) + "–" + f(szTop) : "resistance") + ". Bounces in downtrends usually stall here."
        watch := "A close above " + f(na(szTop) ? bull : szTop) + " would break the wall; a turn back down keeps the downtrend intact."
        tip := "Not a place to buy. If you hold it, these walls are where people usually trim or tighten stops."
    else if turning
        sit := "Trend trying to turn"
        sc := cGld
        means := "The downtrend is still in place, but price closed above the last minor high (" + f(intH) + "), the first sign of a turn."
        watch := "Next confirmations: a close above the 20-day (" + f(d20) + "), then a CHoCH above " + f(lastH) + "."
        tip := "One sign is a hint; three together are a turn. Size small until the CHoCH."
    else if deskQ == "Red" and not na(eq) and math.abs(close - eq) <= 0.5 * dAtr
        sit := "Chop: nobody in control"
        sc := cGld
        means := "The market light is Red and price sits near the middle of its swing (EQ " + f(eq) + ")."
        watch := "A break above " + f(intH) + " or below " + f(intL) + " to pick a direction."
        tip := "Most losses come from trading chop. Doing nothing is a position."
    else if trend == 1
        sit := prem ? "Uptrend, extended" : "Uptrend, pullback zone"
        sc := cUp
        means := prem ? "Bullish structure, but price is in the premium (upper) half of the swing. Buying here is chasing." : "Bullish structure with price in the discount half: where trend pullbacks are usually bought."
        watch := prem ? "Next draw: buy-side liquidity " + f(nB) + ". Better entries come back near demand " + f(dzTop) + "." : "Demand " + f(na(dz) ? na : dz.bot) + "–" + f(dzTop) + " holding; invalid on a close below " + f(lastL) + "."
        tip := prem ? "Let price come to you. Plans entered in discount have better risk/reward." : "Trend + discount + a reaction at demand is the classic swing long."
    else if trend == -1
        sit := prem ? "Downtrend, rally into premium" : "Downtrend, near the lows"
        sc := cDn
        means := prem ? "Bearish structure and price has bounced into the upper half of the swing, where sellers usually return." : "Bearish structure near the lows. Shorting here is late; buying is early."
        watch := "Next draw: sell-side liquidity " + f(nS) + ". A sweep under it then a CHoCH up would arm the long setup."
        tip := "In downtrends, wait for the market to show you the turn (sweep + CHoCH) instead of guessing the bottom."
    else
        sit := "No structure yet"
        means := "Not enough swings on this timeframe."
        watch := "Try the 1H, 4H or daily chart."
        tip := ""
    if showCoach and phone
        table.clear(coach, 0, 0, 1, 7)
        crow(0, syminfo.ticker, deskQ + " · " + sit, sc)
        crow(1, "Means", wrap(means, 34), chart.fg_color)
        crow(2, "Watch", wrap(watch, 34), chart.fg_color)
        crow(3, "Tip", wrap(tip, 34), cGry)
    else if showCoach
        crow(0, "Market", "Desk " + deskQ + " · " + deskAct + " · SPY " + pc(spyC, spy200) + " vs 200d", qc)
        crow(1, syminfo.ticker + (holding ? " (holding)" : ""), dTrend + " daily · " + (trend == 1 ? "bullish" : trend == -1 ? "bearish" : "no") + " structure (" + lastBreak + ")" + (na(eq) ? "" : prem ? " · premium" : " · discount"), dTrend == "Uptrend" ? cUp : dTrend == "Downtrend" ? cDn : cGld)
        crow(2, "Situation", sit, sc)
        crow(3, "What it means", means, chart.fg_color)
        crow(4, "Watch next", watch, chart.fg_color)
        crow(5, "Tip", tip, cGry)
        crow(6, "Desk plan", deskCall == "" ? "Not in the desk list" : deskCall + (na(stp) ? "" : " · stop " + f(stp) + " · T1 " + f(tg1)), chart.fg_color)
        crow(7, "RSI / options", "RSI2 " + str.tostring(dRsi2, "#") + " · RSI14 " + str.tostring(dRsi14, "#") + " · ATR " + str.tostring(100 * dAtr / close, "#.#") + "% · " + (optNote == "" ? "options feed pending" : optNote), cPur)

// ---------------- level-cross alerts (one alert per chart: "Any alert() function call") ----------------
xUp(float p) => not na(p) and close > p and close[1] <= p
xDn(float p) => not na(p) and close < p and close[1] >= p
fire(bool c, string m) =>
    if c
        alert(syminfo.ticker + " " + str.tostring(close, format.mintick) + ": " + m, alert.freq_once_per_bar)
fire(isShort ? xUp(stp) : xDn(stp), "crossed the plan STOP " + str.tostring(stp, format.mintick))
fire(xUp(trig), "through the trigger " + str.tostring(trig, format.mintick) + " (needs a daily close)")
fire(isShort ? xDn(tg1) : xUp(tg1), "target 1 reached " + str.tostring(tg1, format.mintick))
fire(isShort ? xDn(tg2) : xUp(tg2), "target 2 reached " + str.tostring(tg2, format.mintick))
fire(xUp(bull), "above the bull line " + str.tostring(bull, format.mintick))
fire(xDn(bear), "below the bear line " + str.tostring(bear, format.mintick))
fire(xUp(d20) or xDn(d20), "crossed the 20-day " + str.tostring(d20, format.mintick))
fire(xUp(d200) or xDn(d200), "crossed the 200-day " + str.tostring(d200, format.mintick))
fire(xUp(king) or xDn(king), "crossed the king node " + str.tostring(king, format.mintick))
'''

if SHARE:
    TEMPLATE = TEMPLATE.replace('indicator("Desk Pro"', 'indicator("Desk Pro (group)"')
out = (TEMPLATE.replace('__GEN__', gen).replace('__ASOF__', asof).replace('__ROWS__', '\n'.join(rows))
       .replace('__NA__', NA).replace('__QUALITY__', quality).replace('__ACTION__', action))
print(out)
