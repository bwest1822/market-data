"""Archive 5-minute bars for SPY and QQQ from Tradier, so intraday setups can be backtested on real data later.

Tradier keeps only a few weeks of intraday history, so this appends what it has to data/intraday/<T>_5min.csv
every day (duplicates skipped). Run after the close by the pre-market/close snapshot workflow.

  TRADIER_TOKEN=... python3 scripts/intraday_archive.py [TICKERS...]
"""
import csv, datetime as dt, json, os, sys, time, urllib.error, urllib.parse, urllib.request

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
OUT = os.path.join(ROOT, 'data', 'intraday')
BASE = os.environ.get('TRADIER_BASE') or 'https://api.tradier.com/v1'
TOKEN = os.environ.get('TRADIER_TOKEN')
TICKERS = [t.upper() for t in sys.argv[1:]] or ['SPY', 'QQQ']
COLS = ['time', 'open', 'high', 'low', 'close', 'volume', 'vwap']
BACKFILL_DAYS = 35


def get(path, **q):
    url = f'{BASE}/{path}?' + urllib.parse.urlencode(q)
    req = urllib.request.Request(url, headers={'Authorization': f'Bearer {TOKEN}', 'Accept': 'application/json'})
    for _ in range(3):
        try:
            with urllib.request.urlopen(req, timeout=30) as r: return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 429: time.sleep(20); continue
            raise
    raise RuntimeError('rate limited')


def main():
    if not TOKEN: print('TRADIER_TOKEN not set; skipping'); return
    os.makedirs(OUT, exist_ok=True)
    today = dt.date.today()
    for t in TICKERS:
        path = os.path.join(OUT, f'{t}_5min.csv')
        have = {}
        if os.path.exists(path):
            for r in csv.DictReader(open(path)): have[r['time']] = r
        last = max(have)[:10] if have else None
        start = (dt.date.fromisoformat(last) if last else today - dt.timedelta(days=BACKFILL_DAYS))
        js = get('markets/timesales', symbol=t, interval='5min', start=f'{start} 09:30', end=f'{today} 16:00', session_filter='open')
        data = ((js or {}).get('series') or {}).get('data') or []
        if isinstance(data, dict): data = [data]
        added = 0
        for b in data:
            k = b.get('time')
            if not k or k in have: continue
            have[k] = {c: b.get(c) for c in COLS}; added += 1
        with open(path, 'w', newline='') as fh:
            w = csv.DictWriter(fh, fieldnames=COLS); w.writeheader()
            for k in sorted(have): w.writerow({c: have[k].get(c) for c in COLS})
        print(f'{t}: +{added} bars, {len(have)} total')
        time.sleep(0.5)


if __name__ == '__main__':
    main()
