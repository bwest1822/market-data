"""Fetch daily OHLCV (split/dividend-adjusted) from Tiingo's free API into data/<TICKER>.csv.
Free plan: 50 requests/hour, 1,000/day, 500 unique symbols/month. Each ticker costs one request,
so tickers are split into batches of 45 run an hour apart. Incremental: only new days are fetched."""
import os, sys, csv, json, time, datetime as dt, urllib.request, urllib.error
TOKEN = os.environ['TIINGO_TOKEN']; BATCH = int(sys.argv[1]) if len(sys.argv) > 1 else 0; SIZE = 45
tickers = [t.strip() for t in open('tickers.txt') if t.strip() and not t.startswith('#')]
chunk = tickers[BATCH * SIZE:(BATCH + 1) * SIZE]
os.makedirs('data', exist_ok=True); today = dt.date.today().isoformat(); log = []
for t in chunk:
    path = f'data/{t}.csv'; start = '1999-01-01'; rows = []
    if os.path.exists(path):
        rows = list(csv.reader(open(path)))[1:]
        if rows: start = (dt.date.fromisoformat(rows[-1][0]) + dt.timedelta(days=1)).isoformat()
    if start > today: continue
    url = f'https://api.tiingo.com/tiingo/daily/{t.replace(".", "-")}/prices?startDate={start}&token={TOKEN}'
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={'Content-Type': 'application/json'}), timeout=60) as r:
            data = json.load(r)
    except urllib.error.HTTPError as e:
        log.append(f'{t}: HTTP {e.code}'); continue
    except Exception as e:
        log.append(f'{t}: {e}'); continue
    # a split or dividend changes every past adjusted price: refetch the full history now (one extra request),
    # so the file is never missing between runs
    if rows and any(d.get('splitFactor', 1) != 1 or d.get('divCash', 0) for d in data):
        try:
            full_url = f'https://api.tiingo.com/tiingo/daily/{t.replace(".", "-")}/prices?startDate=1999-01-01&token={TOKEN}'
            with urllib.request.urlopen(urllib.request.Request(full_url, headers={'Content-Type': 'application/json'}), timeout=120) as r:
                data = json.load(r)
            rows = []; time.sleep(1)
            log.append(f'{t}: corporate action, refetched full history')
        except Exception as e:
            log.append(f'{t}: corporate action, full refetch failed ({e}); kept old file'); continue
    new = [[d['date'][:10], d['adjOpen'], d['adjHigh'], d['adjLow'], d['adjClose'], d['adjVolume']] for d in data if d.get('adjClose') is not None]
    if not new: continue
    with open(path, 'a' if rows else 'w', newline='') as f:
        w = csv.writer(f)
        if not rows: w.writerow(['date', 'open', 'high', 'low', 'close', 'volume'])
        w.writerows(new)
    log.append(f'{t}: +{len(new)} bars'); time.sleep(1)
print('\n'.join(log))
