"""Holdings levels from the market-data repo: python3 hold.py [premarket.json path]. Prints JSON per holding."""
import csv, json, sys
H = ["IREN","NBIS","NVDA","OKLO","GOOG","ORCL"]
import os
R = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'data') + '/'
pm = json.load(open(sys.argv[1] if len(sys.argv) > 1 else R + 'premarket.json'))
out = {}
for t in H:
    rows = list(csv.DictReader(open(R + t + '.csv')))
    c = [float(r['close']) for r in rows]; h = [float(r['high']) for r in rows]; l = [float(r['low']) for r in rows]
    sma = lambda n: round(sum(c[-n:]) / n, 2) if len(c) >= n else None
    q = pm['quotes'].get(t) or {}
    last = q.get('last')
    out[t] = dict(close=c[-1], date=rows[-1]['date'], now=last, ts=q.get('ts'), chg=round(100 * (last / c[-1] - 1), 2) if last else None,
                  sma20=sma(20), sma50=sma(50), sma200=sma(200), hi20=max(h[-20:]), lo20=min(l[-20:]), hi52=max(h[-252:]), lo52=min(l[-252:]),
                  chg5=round(100 * (c[-1] / c[-6] - 1), 1), chg21=round(100 * (c[-1] / c[-22] - 1), 1))
print(json.dumps(out, indent=1))
