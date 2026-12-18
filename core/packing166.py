import re
from collections import Counter

SIZES = dict(zip(['36-38','38-40','40-42','42-44','44-46','46-48','2XL'],
                 ['M','L','XL','XXL','3XL','4XL','XXL']))


def packing(rows):
    groups = {}
    counts = Counter()
    for r in rows:
        if not r.get('total'):
            continue
        name, *parts = [x.strip() for x in r['title'].split('|')]
        match = re.search(r'مدل\s+(.+?)(?:\s+مجموعه|$)', name)
        code = match[1].strip() if match else name
        if 'دارما' in name and code in ('6','06') and 'مجموعه 6 عددی' in name:
            code = 'pack6'
        if 'تکوین' in name:
            code = 'تکوین ' + code
        raw = parts[0] if parts else ''
        size = SIZES.get(raw, raw or 'بررسی')
        if raw not in SIZES and raw not in ('S','M','L','XL','XXL','3XL','4XL'):
            size = 'بررسی ' + raw
        color = ' | '.join(p for p in parts[1:] if not p.startswith('گارانتی'))
        key = (code, size, color)
        g = groups.setdefault(key, dict(code=code,size=size,color=color,qty=0,labels=[]))
        qty = (r['due'] or 0) + (r['tomorrow'] or 0)
        counts.update(due=r['due'] or 0, tomorrow=r['tomorrow'] or 0,
                      unknown=r['total'] if r['tomorrow'] is None else 0,
                      later=0 if r['tomorrow'] is None else r['total']-qty)
        if qty:
            g['qty'] += qty
            g['labels'].append(f"{raw} × {qty} (DKPC {r['pk']})")
    return [groups[k] for k in sorted(groups) if groups[k]['qty']], dict(counts)
