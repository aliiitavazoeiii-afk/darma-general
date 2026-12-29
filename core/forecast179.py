"""Piece demand by (physical color, size). Zero means depleted, negative means short."""
from collections import Counter
from datetime import timedelta
from math import ceil
from .assistant_plan import normal

def estimate(days, today):
    first = min((d for d in days if d < today and normal(d)), default=today)
    samples = []
    d = today - timedelta(days=1)
    while d >= first:
        if normal(d):
            samples.append(days.get(d, {}))
        d -= timedelta(days=1)
    n = len(samples)
    if not n:
        return {}, 0
    def totals(rows):
        out = Counter()
        for row in rows:
            out.update(row)
        return out
    lifetime, month, week = map(totals, (samples, samples[:28], samples[:7]))
    rates = {}
    for k in month:
        if month[k] <= 0:
            continue
        fast = week[k] / min(n,7)
        slow = month[k] / min(n,28)
        # Compare past one-step predictions on held-out complete days.
        err7 = err28 = 0
        for i in range(min(14,max(n-28,0))):
            actual = samples[i].get(k,0)
            history = samples[i+1:i+29]
            err7 += abs(actual-sum(x.get(k,0) for x in history[:7])/7)
            err28 += abs(actual-sum(x.get(k,0) for x in history)/28)
        w = (1+err28)/(2+err7+err28)
        rates[k] = .9*(w*fast+(1-w)*slow)+.1*lifetime[k]/n
    return rates,n

def project(qty, rate, booked, days):
    values = []
    demand = 0
    for i in range(days+1):
        # Today is already reflected in inventory. Only add unmatched commitments.
        demand += max(booked[i] if i<len(booked) else 0, rate if i else 0)
        values.append(qty-ceil(demand-1e-8))
    return values

def depletion(seq):
    return next((i for i,v in enumerate(seq) if v<=0),None)

def timeline(stock, rates, booked, days, mode):
    result = []
    for key in set(stock)|set(rates)|set(booked):
        color,size = key
        loc = stock.get(key,{})
        office,warehouse,home = [loc.get(k,0) for k in ('office','khorshid','home')]
        total = office + warehouse + home
        available = {'office':office,'both':office+warehouse,'all':total}[mode]
        orders = booked.get(key,[0]*3)
        rate = rates.get(key,0)
        horizon = max(7,days)
        seq = project(available,rate,orders,horizon)
        desk = project(office,rate,orders,horizon)
        out, empty = depletion(seq),depletion(desk)
        due = min((x for x in (out,empty) if x is not None),default=99)
        source = 'خورشید' if warehouse>0 else ('خانه' if home>0 else '')
        transfer = min(warehouse if warehouse>0 else max(home,0), max(0,1-desk[days]))
        risk = out is not None and out<=days
        action = 'تأمین' if risk else 'انتقال'
        if not rate and not sum(orders) and min(office,available)>=0:
            action = 'بدون سابقه'
            risk=False
            if office>0:
                transfer=0
            due = 99
        elif due>days:
            action = 'کافی'
        if transfer:
            action = 'انتقال'
        result.append(dict(missing=office<=0,source=source,color=color,size=size,office=office,warehouse=warehouse,home=home,
            qty=available,rate=rate,orders=orders,seq=seq[:days+1],due=due,empty=empty,
            out=out,transfer=transfer,action=action,need=max(0,1-seq[days]),
            risk=risk,remaining=seq[days],short=seq[days]<0))
    return sorted(result,key=lambda r:(r['due'],r['remaining'],r['color'],r['size']))

def eligible(row):
    return (row.get('active') is True and str(row.get('id','')).isdigit()
            and int(row['id'])>0 and all(str(row.get(k))=='0'
            for k in ('warehouse_stock','on_the_way_stock')))

def reasons(parts, index, policy):
    result=[]
    for key,n in parts.items():
        cell=index.get(key)
        if not cell or not cell.get('known'):
            return []
        free=cell['qty']-sum(cell['orders'])
        if free<n or (policy=='forecast' and cell['seq'][2]<n and cell['rate']>0):
            result.append(key[0])
    return sorted(result)
