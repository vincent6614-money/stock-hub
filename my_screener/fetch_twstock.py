"""分批下載上市櫃股票日線。資料儲存於 my_data/prices/。"""
import argparse
import csv
import json
import os
import re
import time
from datetime import date, datetime
from pathlib import Path

import twstock

BASE = Path('my_data')
PRICES = BASE / 'prices'
STATE = BASE / 'fetch_state.json'
FIELDS = ['date', 'market', 'code', 'name', 'open', 'high', 'low', 'close', 'volume_shares', 'turnover', 'transactions']


def universe():
    result = []
    for code, info in twstock.codes.items():
        market = str(info.market)
        if re.fullmatch(r'\d{4}', str(code)) and info.type == '股票' and market in ('上市', '上櫃'):
            result.append((code, info.name, market))
    return sorted(result)


def existing(path):
    if not path.exists():
        return {}
    with path.open(encoding='utf-8-sig', newline='') as f:
        return {r['date']: r for r in csv.DictReader(f)}


def save(path, rows):
    data = existing(path)
    for row in rows:
        data[row['date']] = row
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix('.tmp')
    with temp.open('w', encoding='utf-8-sig', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(data[k] for k in sorted(data))
    temp.replace(path)
    return len(data)


def fetch(code, name, market, start_year, start_month, incremental):
    path = PRICES / f'{code}.csv'
    old = existing(path)
    if incremental and old:
        # 重新抓最後一個月，允許官方修正資料
        last = date.fromisoformat(max(old))
        year, month = last.year, last.month
    else:
        year, month = start_year, start_month
    stock = twstock.Stock(code, initial_fetch=False)
    stock.fetch_from(year, month)
    rows = []
    for d in stock.data:
        if d.close is None or d.capacity is None:
            continue
        rows.append(dict(date=d.date.strftime('%Y-%m-%d'), market=market,
                         code=code, name=name, open=d.open, high=d.high,
                         low=d.low, close=d.close, volume_shares=d.capacity,
                         turnover=d.turnover, transactions=d.transaction))
    if not rows:
        raise ValueError('沒有有效日線資料')
    return save(path, rows), len(rows)


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--batch-size', type=int, default=8)
    p.add_argument('--start-year', type=int, default=2026)
    p.add_argument('--start-month', type=int, default=6)
    p.add_argument('--delay', type=float, default=6)
    p.add_argument('--codes', nargs='*', help='指定測試股票代號，例如 2330 6488')
    p.add_argument('--refresh-codes', action='store_true')
    args = p.parse_args()
    if not 1 <= args.batch_size <= 30 or args.delay < 5:
        p.error('batch-size 需為 1~30，delay 至少 5 秒')
    if not (2000 <= args.start_year <= date.today().year and 1 <= args.start_month <= 12):
        p.error('起始年月無效')
    if date(args.start_year, args.start_month, 1) > date.today():
        p.error('起始月份不可晚於今日')
    BASE.mkdir(exist_ok=True)
    if args.refresh_codes:
        twstock.__update_codes()
    stocks = universe()
    if not stocks:
        raise RuntimeError('股票清單為空，請確認 twstock 代號資料')
    lookup = {c: (c,n,m) for c,n,m in stocks}
    if args.codes:
        missing = [c for c in args.codes if c not in lookup]
        if missing:
            raise ValueError('找不到上市櫃普通股：' + ', '.join(missing))
        targets = [lookup[c] for c in args.codes]
        next_cursor = None
    else:
        state = json.loads(STATE.read_text(encoding='utf-8')) if STATE.exists() else {}
        cursor = int(state.get('cursor', 0)) % len(stocks)
        targets = [stocks[(cursor+i) % len(stocks)] for i in range(min(args.batch_size, len(stocks)))]
        next_cursor = (cursor + len(targets)) % len(stocks)
    failures = []
    for i, (code, name, market) in enumerate(targets, 1):
        try:
            total, received = fetch(code, name, market, args.start_year, args.start_month, incremental=True)
            print(f'[{i}/{len(targets)}] {market} {code} {name}: 本次 {received} 筆，累計 {total} 筆', flush=True)
        except Exception as exc:
            print(f'[{i}/{len(targets)}] {code} 失敗: {exc}', flush=True)
            failures.append(code)
        time.sleep(args.delay)
    if next_cursor is not None:
        # 失敗時保留批次起點，下次重試；成功才前進
        if not failures:
            STATE.write_text(json.dumps({'cursor':next_cursor, 'updated_at':datetime.now().isoformat(timespec='seconds')}, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    if failures:
        raise SystemExit('部分抓取失敗: ' + ', '.join(failures))

if __name__ == '__main__':
    main()
