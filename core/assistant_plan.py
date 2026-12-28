"""Pure, read-only planning rules. Quantities are individual garments, except pack rates."""
from collections import defaultdict, Counter
from datetime import date, timedelta
from math import ceil

# Azar 1405: seller identified the whole month as distorted by Black Friday.
PROMO = (date(2026, 11, 22), date(2026, 12, 21))
HORIZON = 7


def normal(day):
    return not PROMO[0] <= day <= PROMO[1]


def rates(days, today):
    """Daily demand including calendar zeros. Today's unfinished sales affect stock only."""
    past = [d for d in days if d < today and normal(d)]
    if not past:
        return {}, 0
    count, lifetime, recent = 0, Counter(), Counter()
    day = today - timedelta(days=1)
    first = min(past)
    while day >= first:
        if normal(day):
            count += 1
            if day in days:
                lifetime.update(days[day])
                if count <= 28:
                    recent.update(days[day])
        day -= timedelta(days=1)
    # Retain long history but retire dormant variants with no recent demand.
    result = {k: .75 * q / min(count, 28) + .25 * lifetime[k] / count
              for k, q in recent.items() if q > 0}
    return result, count


def shortage_rows(stock, daily, lots, fabric):
    risks = []
    for key in set(stock) | set(daily):
        color, size = key
        qty, rate = stock.get(key, 0), daily.get(key, 0)
        if qty < 0:
            due = 0
        elif rate > 0:
            due = max(1, ceil(qty / rate - 1e-9))
        else:
            continue
        if due <= HORIZON:
            need = max(1, ceil(rate * HORIZON - 1e-9) - qty)
            risks.append((due, -need, color, size, qty))
    grouped = {}
    for due, neg, color, size, qty in sorted(risks):
        row = grouped.setdefault(color, dict(color=color, due=due, items=[], need=0))
        row["items"].append(dict(size=size, qty=qty, need=-neg, due=due))
        row["need"] -= neg
    for color, row in grouped.items():
        pending = lots.get(color, [])
        left = sum(x["left"] for x in pending)
        available = fabric.get(color, {})
        row["lots"] = pending
        row["left"] = left
        row["short"] = max(0, row["need"] - left)
        row["tailor"] = available.get("tailor", 0)
        row["store"] = available.get("warehouse", 0)
        row["depot"] = available.get("depot", 0)
        row["check"] = bool(available.get("check"))
        row["action"] = ("پیگیری تحویل" if left else
                         "هماهنگی برش" if row["tailor"] else
                         "تحویل پارچه به خیاط" if row["store"] or row["depot"] else
                         "بررسی پارچه" if row["check"] else "بررسی خرید پارچه")
    return list(grouped.values())


def elastic_plan(stock, consumption, today, lead):
    """Consumption is kg per calendar day keyed by (material label, width)."""
    rows = []
    for key in sorted(set(stock) | set(consumption)):
        amount = stock.get(key, 0)
        rate = consumption.get(key, 0)
        days = max(0, int(amount / rate)) if rate > 0 else None
        order = today + timedelta(days=max(0, days - lead)) if days is not None else None
        rows.append(dict(label=key[0], width=key[1], kg=amount, days=days, order=order,
                         urgent=days is not None and days <= lead))
    return sorted(rows, key=lambda x: x["days"] if x["days"] is not None else float("inf"))
