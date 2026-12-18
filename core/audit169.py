from collections import Counter


def audit(rows, products, stock, home):
    needed = Counter()
    covered = 0
    unchecked = []
    for row in rows:
        n = row.get('total')
        if not n:
            continue
        p = products.get(row.get('label'))
        if not p or not p['recipe']:
            unchecked.append(row)
            continue
        covered += n
        for key, qty in p['recipe'].items():
            needed[key] += qty * n
    lines = []
    for key, n in sorted(needed.items()):
        h, k = home.get(key, 0), stock.get(key, 0)
        transfer = min(max(0,h), max(0,n-max(0,k)))
        lines.append(dict(size=key[0], color=key[1], need=n, home=h, stock=k,
                          transfer=transfer, remaining=max(0,n-max(0,k)-transfer)))
    return dict(lines=lines, covered=covered, unchecked=unchecked, units=sum(needed.values()),
                take=sum(x['transfer'] for x in lines), gap=sum(x['remaining'] for x in lines))
