from collections import Counter, defaultdict
from datetime import datetime, timedelta
from time import sleep
from zoneinfo import ZoneInfo
import re
from .packing166 import SIZES

def dates(rows, today, get):
    by_id = defaultdict(Counter)
    ids = set()
    for page in range(1,81):
        data = get(f'/open-api/v1/orders?page={page}&size=10',timeout=10)['data']
        pager = data['pager']
        totals = int(pager['total_pages']), int(pager['total_rows'])
        if page == 1:
            expected = totals
        if totals != expected or int(pager['page']) != page or totals[0] > 80:
            raise ValueError('pagination')
        for x in data['items']:
            key = int(x['order_item_id'])
            n = int(x['quantity'])
            dt = datetime.fromisoformat(x['commitment_date'])
            if key in ids or not dt.tzinfo or n <= 0:
                raise ValueError('order')
            ids.add(key)
            day = dt.astimezone(ZoneInfo('Asia/Tehran')).date()
            by_id[int(x['product_variant_id'])][day] += n
        if page >= totals[0]:
            break
        sleep(.12)
    if len(ids) != totals[1]:
        raise ValueError('incomplete')
    result = Counter(order_rows=len(ids), order_units=sum(sum(v.values()) for v in by_id.values()))
    for r in rows:
        if not r['total']:
            continue
        days = by_id[r['pk']]
        due = sum(n for d,n in days.items() if d <= today)
        tomorrow = days[today+timedelta(days=1)]
        if sum(days.values()) != r['total'] or due != r['due']:
            result['unmatched_variants'] += 1
            continue
        if r['tomorrow'] is None:
            result['resolved_units'] += tomorrow
            result['resolved_variants'] += 1
            r['tomorrow'] = tomorrow
        elif tomorrow != r['tomorrow']:
            result['conflicts'] += 1
            r['tomorrow'] = None
    return dict(result)


def norm(code):
    if re.fullmatch(r'(?:pack|PACK|D|rah|bear) +[0-9]+', code):
        code = code.replace(' ', '')
    if code in ('06','6','pack6','PACK-6'):
        return 'pack6'
    if re.fullmatch(r'(?:pack|PACK|D|rah|bear)-?[0-9]+', code):
        return code.replace('-','').lower()
    return code


def match(title, catalog):
    fields = [v.strip() for v in title.split('|')]
    if len(fields)<2 or 'تکوین' in fields[0]:
        return ''
    m = re.search(r'مدل\s+(\S+)\s+مجموعه\s+(\d+)\s+عددی$',fields[0])
    if not m or ('دارما' not in fields[0] and m[1]!='400'):
        return ''
    candidates = catalog.get((norm(m[1]),SIZES.get(fields[1],fields[1]),int(m[2])),[])
    return candidates[0] if len(candidates)==1 else ''
