"""Run via manage.py shell. Read-only unless an exact preview token is supplied."""
import os, hashlib
from collections import Counter
from datetime import date
from django.db import transaction, connection
from core.models import (Brand, InventoryAdjustment, InventoryMovement, SaleDay,
    SaleLine, SaleAllocation, SaleShortage, StockLocation, StockBalance)
from core.final_services import _stock, _record_stock

DAY = date(2026, 12, 29)
MARK = 'DARMA-STOCKTAKE-1405-10-08-A'
TOKEN = os.environ.get('OFFICE_APPLY', '')

def require(ok, msg):
    if not ok:
        raise RuntimeError('STOP: '+msg)

def run():
    with transaction.atomic():
        with connection.cursor() as cur:
            if TOKEN:
                cur.execute("SET LOCAL lock_timeout='8s'")
                cur.execute("LOCK TABLE core_saleday, core_saleline, core_saleallocation, core_saleshortage, core_stockbalance, core_inventorymovement IN SHARE ROW EXCLUSIVE MODE")
            else:
                cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        brand = Brand.objects.get(name='دارما')
        home = StockLocation.objects.get(key='home')
        office = StockLocation.objects.get(key='office')
        print('DATE', DAY, 'RECENT', list(SaleDay.objects.order_by('-date').values_list('date',flat=True)[:3]))
        lines = list(SaleLine.objects.filter(day__date=DAY,product_size__product__brand=brand,
            quantity__gt=0).select_related('product_size__product','product_size__size').order_by('id'))
        counts = Counter()
        for l in lines:
            for loc, qty in l.allocations.values_list('location__key','qty'):
                counts[loc] += qty
        print('DARMA PIECES BY SOURCE',dict(counts))
        if not counts['home']:
            print('NO HOME ALLOCATIONS TO MOVE')
            return
        cutoff = InventoryAdjustment.objects.filter(brand=brand,note=MARK,applied=True).order_by('-created_at').first()
        require(cutoff,'No confirmed stocktake marker; review dates first')
        balances = StockBalance.objects.filter(brand=brand)
        def snapshot():
            return {(l,s,c):q for l,s,c,q in balances.values_list('location_id','size_id','color_id','qty')}
        before = snapshot()
        planned = Counter(before)
        jobs = []
        audit = []
        for line in lines:
            aa = list(line.allocations.select_related('color').order_by('id'))
            if not any(a.location_id==home.pk for a in aa):
                continue
            sid = line.product_size.size_id
            ref = 'sale:%s' % line.pk
            require(all(a.location_id==home.pk and a.qty>0 for a in aa),ref+' mixed sources')
            require(line.inventory_applied_quantity==line.quantity and
                    sum(a.qty for a in aa)==line.shorts_count,ref+' incomplete allocations')
            net = Counter()
            moves = InventoryMovement.objects.filter(brand=brand,reference=ref) | InventoryMovement.objects.filter(brand=brand,reference__startswith=ref+':')
            for m in moves.order_by('id'):
                require(m.created_at>cutoff.created_at and m.location_id==home.pk and m.size_id==sid,
                        ref+' movement before count or unexpected location')
                net[m.color_id] -= m.delta
            actual = Counter()
            gaps = Counter()
            for a in aa:
                actual[a.color_id]+=a.qty
                h=(home.pk,sid,a.color_id)
                o=(office.pk,sid,a.color_id)
                gaps[a.color_id]+=max(0,a.qty-max(0,planned[o]))
                planned[h]+=a.qty
                planned[o]-=a.qty
            require(dict((c,q) for c,q in net.items() if q)==dict(actual),ref+' ledger mismatch')
            resolved=set(line.shortages.filter(resolved=True).values_list('source_color_id',flat=True))
            require(not any(q and c in resolved for c,q in gaps.items()),ref+' resolved shortage needs review')
            audit.append([line.pk,line.quantity,sid,[(a.pk,a.color_id,a.qty,a.is_replacement) for a in aa],
                          list(line.shortages.order_by('pk').values_list('pk','qty','source_color_id','target_color_id','resolved'))])
            jobs.append((line,aa,gaps))
            print(ref,line.product_size.product.code,line.product_size.size.name,[(a.color.name,a.qty) for a in aa])
        require(sum(before.values())==sum(planned.values()),'total changed')
        token=hashlib.sha256(repr((DAY,audit,sorted(before.items()))).encode()).hexdigest()[:20]
        for loc in [home,office]:
            print(loc.key, sum(q for k,q in before.items() if k[0]==loc.pk),'->',sum(q for k,q in planned.items() if k[0]==loc.pk))
        print('LINES',len(jobs),'PIECES',counts['home'],'OFFICE SHORTAGE PIECES',sum(sum(g.values()) for _,_,g in jobs))
        if not TOKEN:
            print('PREVIEW ONLY. TOKEN',token)
            return
        require(token==TOKEN,'preview changed; run preview again')
        for line,aa,gaps in jobs:
            for a in aa:
                for loc,d in [(home,a.qty),(office,-a.qty)]:
                    kw=dict(brand=brand,size=line.product_size.size,color=a.color,location=loc)
                    b=_stock(**kw)
                    b.qty+=d
                    b.save(update_fields=['qty'])
                    _record_stock(**kw,movement_type=InventoryMovement.ADJUST,delta=d,
                                  reference=f'sale:{line.pk}:office-correction-v178')
                a.location=office
                a.save(update_fields=['location'])
            line.shortages.filter(resolved=False).delete()
            for cid,q in gaps.items():
                if q:
                    SaleShortage.objects.create(sale_line=line,source_color_id=cid,qty=q)
            require(not line.allocations.exclude(location=office).exists(),'allocation check')
        require(snapshot()==dict(planned),'balance check')
    print('OFFICE CORRECTION COMMITTED')
run()
