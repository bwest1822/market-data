"""Snapshot pre-market / intraday prices from Tiingo's free IEX feed for every ticker in tickers.txt.
One request covers all tickers. IEX's extended session starts 8:00 AM ET (7:00 AM Central), so pre-market
prices exist from then on; trading on IEX before the open is thin, so treat them as indications.
Writes data/premarket.json."""
import os, json, datetime as dt, urllib.request
TOKEN = os.environ['TIINGO_TOKEN']
tickers = [t.strip() for t in open('tickers.txt') if t.strip() and not t.startswith('#')]
url = 'https://api.tiingo.com/iex/?tickers=' + ','.join(t.lower() for t in tickers) + '&token=' + TOKEN
with urllib.request.urlopen(urllib.request.Request(url, headers={'Content-Type': 'application/json'}), timeout=60) as r:
    rows = json.load(r)
out = {}
for q in rows:
    t = (q.get('ticker') or '').upper(); last = q.get('last') or q.get('tngoLast') or q.get('mid')
    prev = q.get('prevClose')
    if not t or last is None: continue
    out[t] = dict(last=last, prev=prev, chg=round(100 * (last / prev - 1), 2) if prev else None, bid=q.get('bidPrice'), ask=q.get('askPrice'),
                  vol=q.get('volume'), ts=q.get('lastSaleTimestamp') or q.get('timestamp'), quote_ts=q.get('quoteTimestamp'))
now = dt.datetime.now(dt.timezone.utc)
json.dump(dict(fetched=now.strftime('%Y-%m-%dT%H:%M:%SZ'), source='Tiingo IEX (free, IEX exchange only)', n=len(out), quotes=out), open('data/premarket.json', 'w'), indent=0)
print(f'{len(out)} quotes; sample:', {k: out[k] for k in list(out)[:3]})
