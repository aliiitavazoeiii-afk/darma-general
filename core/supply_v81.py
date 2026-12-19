"""Read-only Digikala inputs. Never persist raw order/customer data."""
import fcntl
import json
import os
import tempfile
from collections import Counter
from math import ceil
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlencode

from django.utils import timezone
from .digikala_client_v40 import get_json

ROOT = Path('/var/lib/darma-supply')


def save(name, value):
    ROOT.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile('w', dir=ROOT, delete=False) as f:
        json.dump(value, f, ensure_ascii=False)
    os.replace(f.name, ROOT / name)


def read(name):
    file = ROOT / name
    return json.loads(file.read_text()) if file.exists() else {}


def number(n):
    if not str(n).isdigit():
        raise ValueError('quantity')
    return int(n)


def scan(endpoint, cutoff=None, probe=False):
    params = {'size': 10 if probe else 50}
    if endpoint == 'commitments':
        params.update(sort='variant_id', order='asc')
    if cutoff:
        params['search[to_commitment_date]'] = cutoff.isoformat()
    rows = []
    for page in range(1, 41):
        params['page'] = page
        data = get_json('/open-api/v1/' + endpoint + '?' + urlencode(params), timeout=8)['data']
        items = data['items']
        if not isinstance(items, list) or not all(isinstance(x, dict) for x in items):
            raise ValueError('items')
        rows.extend(items)
        if probe:
            return rows
        pager = data['pager']
        pages = number(pager['total_pages'])
        if page == 1:
            expected = pages
        if expected != pages or (not items and pages > 1) or (not pages and items):
            raise ValueError('pager')
        if page >= pages:
            if 'total_rows' in pager and number(pager['total_rows']) != len(rows):
                raise ValueError('total')
            return rows
    raise ValueError('limit')


def indexed(items, key):
    result = {}
    for row in items:
        pk = number(row[key])
        if not pk or pk in result:
            raise ValueError('duplicate')
        result[pk] = row
    return result


def error_label(exc):
    status = getattr(exc, 'status_code', None)
    if status:
        return 'HTTP ' + str(status)
    if isinstance(exc, KeyError):
        return 'missing ' + str(exc.args[0])[:40]
    if isinstance(exc, ValueError):
        return 'invalid data'
    return type(exc).__name__


def collect(probe=False):
    ROOT.mkdir(parents=True, exist_ok=True)
    with (ROOT / 'sync.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return _collect(probe)


def _collect(probe):
    now = timezone.localtime()
    today = now.date()
    status, rows = {}, []

    def fetch(label, endpoint, key, day=None):
        try:
            values = indexed(scan(endpoint, day), key)
            status[label] = len(values)
            return values
        except Exception as exc:
            status[label] = error_label(exc)
            return None

    orders = fetch('commitments', 'commitments', 'variantId')
    stock = fetch('inventory', 'inventories', 'product_variant_id')
    future = fetch('tomorrow', 'commitments', 'variantId', today + timedelta(days=1)) if orders else {}
    try:
        meta = get_json('/open-api/v1/commitments/metadata')['data']['summary_statistics']
        status['metadata_total'] = number(meta['totalCommitments'])
    except Exception as exc:
        status['metadata_total'] = error_label(exc)
    if probe:
        for path in ('orders/history', 'orders', 'packages'):
            try:
                sample = scan(path, probe=True)
                status[path] = {'sample': len(sample), 'fields': sorted({k for x in sample for k in x})[:60]}
            except Exception as exc:
                status[path] = error_label(exc)
        save('probe.json', status)
    invalid = 0
    for pk in sorted(set(orders or {}) | set(stock or {})):
        a, b = (orders or {}).get(pk, {}), (stock or {}).get(pk, {})
        item = dict(pk=pk, title=a.get('titleFa') or b.get('title') or '—',
                    due=None, total=None, free=None, tomorrow=None)
        try:
            if orders is not None:
                c = a['commitment'] if a else dict(all=0, today=0, delayed=0, nextDays=0)
                due = number(c['today']) + number(c['delayed'])
                total = number(c['all'])
                if total != due + number(c['nextDays']):
                    raise ValueError('dates')
                item.update(due=due, total=total)
                if b:
                    reserve = number(b['reserve'])
                    sellable = max(0, number(b['available']) - number(b['marketplace_seller_stock']) + reserve)
                    item['free'] = max(0, sellable - max(0, reserve - total))
                if total == due:
                    item['tomorrow'] = 0
                elif future is not None and pk not in future and not due:
                    item['tomorrow'] = 0
                elif future and pk in future:
                    through = number(future[pk]['commitment']['all'])
                    if due <= through <= total:
                        item['tomorrow'] = through - due
        except (ValueError, KeyError, TypeError):
            invalid += 1
        rows.append(item)
    if future and set(future) - set(orders or {}):
        invalid += 1
    if timezone.localdate() != today:
        invalid += 1
    if any(r['total'] and r['tomorrow'] is None for r in rows):
        from .reconcile167 import dates
        try:
            status.update(dates(rows, today, get_json))
        except Exception as exc:
            status['order_check'] = error_label(exc)
    if timezone.localdate() != today:
        invalid += 1
    status['tomorrow_units'] = sum(r['tomorrow'] or 0 for r in rows)
    status['undated_units'] = sum(r['total'] or 0 for r in rows if r['tomorrow'] is None)
    status.update(invalid=invalid, unknown_free=sum(x['free'] is None for x in rows),
                  unknown_dates=sum(x['tomorrow'] is None for x in rows),
                  open_packs=sum(x['total'] or 0 for x in rows))
    status['in_transit'] = sum(int(a.get('onTheWay') or 0) for a in (orders or {}).values()
                               if str(a.get('onTheWay')).isdigit())
    ready = status['metadata_total'] == status['open_packs'] and bool(stock) and orders is not None and not invalid and not status['unknown_free'] and not status['unknown_dates']
    snap = dict(at=now.isoformat(), status=status, rows=rows, ready=ready)
    save('latest.json', snap)
    if ready:
        save(str(today) + '.json', snap)
    return status


def allocate(products, balances, capacity, buffer_days):
    """First shipment only. Protect all commitments and unbooked demand across codes."""
    available = Counter(balances)
    ranked = Counter()
    for p in products:
        ranked[p['code']] += p['sold']
        p['plan'] = 0
        p['reserve'] = max(p['open'], ceil(p['sold'] * buffer_days / 28))
        for key, qty in p['recipe'].items():
            available[key] -= qty * p['reserve']
    top = {code for code, count in ranked.most_common(5) if count}
    remaining = max(0, capacity - sum(p['open'] for p in products))
    for p in products:
        p['top'] = p['code'] in top
        days = 5 if p['top'] else 2
        p['target'] = max(0, ceil(p['sold'] * days / 28) - p['free'])
    # Progressive coverage, fastest movers first within each day.
    for day in range(1, 6):
        for p in sorted(products, key=lambda x: (not x['top'], -x['sold'])):
            if p['hold'] or not p['recipe']:
                continue
            need = min(p['target'], ceil(day * p['sold'] / 28) - p['free'])
            limit = min(available[k] // n for k, n in p['recipe'].items())
            take = max(0, min(remaining, need - p['plan'], limit))
            p['plan'] += take
            remaining -= take
            for key, qty in p['recipe'].items():
                available[key] -= take * qty
    return {k: -n for k, n in available.items() if n < 0}
