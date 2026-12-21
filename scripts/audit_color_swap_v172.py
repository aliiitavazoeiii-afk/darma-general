"""Read-only V172 inventory audit. Run with manage.py shell, never on a write path."""
from collections import Counter
import json
from hashlib import sha1
from pathlib import Path
from importlib.util import find_spec
from django.urls import resolve
from django.db import connection, transaction
from django.db.models import Q
from django.utils import timezone
from core.models import InventoryMovement as M, SaleLine, StockBalance, Brand

def emit(tag, value):
    print(tag, json.dumps(value, ensure_ascii=False, default=str, sort_keys=True))

def key(m):
    return (m.brand.name, m.size.name, m.location.key, m.color.name,
            m.brand_id, m.size_id, m.location_id, m.color_id)

def cells(counter):
    return [dict(brand=k[0], size=k[1], location=k[2], color=k[3], qty=v,
                 brand_id=k[4], size_id=k[5], location_id=k[6], color_id=k[7])
            for k,v in sorted(counter.items()) if v]

def row(m):
    return dict(id=m.pk, at=timezone.localtime(m.created_at).isoformat(),
                reference=m.reference, type=m.movement_type,
                brand=m.brand.name, size=m.size.name, location=m.location.key,
                color=m.color.name, color_id=m.color_id, qty=m.delta)

BASELINE_BLOBS = {
    "core/daily_color_swap_v172.py": "e5897463f449057793edce610a7262c022e693fa",
    "core/final_services.py": "396701152d0c6e9e2af8f3ee82c1033c76da5d5e",
    "core/urls.py": "f8b90cae0fba791d257612f88b3e675224e787db",
    "core/excel_sales.py": "752c6f23db40421d3c327fd25167dc45c69728f3",
    "core/sale_inventory_v19.py": "382558ea353c2006b078e29952eee905131a0e40",
    "templates/core/_daily_sale_row_v160.html": "48154031942ad1c8946240e842d2c6ff8bfcc3b5",
    "templates/core/_daily_inline_script_v161.html": "55415d6c097b19ac16f1b78e78dee07286b4df93",
}

def running_code():
    root=Path(find_spec("core").origin).parent.parent
    for name,expected in BASELINE_BLOBS.items():
        path=root/name
        actual=None
        if path.is_file():
            data=path.read_bytes()
            actual=sha1(f"blob {len(data)}\0".encode()+data).hexdigest()
        emit("CONTAINER_FILE",{"path":name,"blob":actual,"matches_v172":actual==expected})
    for url in ("/sales/shortage/1/resolve/","/sales/report-line/1/color-swap/"):
        try:
            match=resolve(url)
            emit("CONTAINER_ROUTE",{"url":url,"view":match.func.__module__+"."+match.func.__name__})
        except Exception as exc:
            emit("CONTAINER_ROUTE",{"url":url,"error":type(exc).__name__})


def audit():
    # The DB enforces a consistent read-only snapshot. No updates, locks or repair.
    if connection.vendor != "postgresql":
        raise RuntimeError("Run on PostgreSQL with read-only transaction")
    with transaction.atomic():
        with connection.cursor() as c:
            c.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            c.execute("SHOW transaction_read_only")
            assert c.fetchone()[0] == "on"
        running_code()
        scan()

def scan():
    swaps={}
    for m in M.objects.filter(reference__regex=r"^sale:[0-9]+:color-swap-v172$").order_by("id"):
        swaps.setdefault(int(m.reference.split(":")[1]),[]).append(m)
    emit("SWAP_LINES", {"count":len(swaps),"movement_rows":sum(map(len,swaps.values())),
                       "first_swap":min((v[0].created_at for v in swaps.values()),default=None)})
    counts=Counter()
    for pk, sm in sorted(swaps.items()):
        ref=f"sale:{pk}"; alt=f"anbaresh-sale:{pk}"
        recs={ref+":recalc",alt+":recalc",ref+":variant-recalc"}
        events=list(M.objects.filter(Q(reference=ref)|Q(reference__startswith=ref+":")|
                     Q(reference=alt)|Q(reference__startswith=alt+":"))
                    .select_related("brand","size","location","color").order_by("id"))
        after=[m for m in events if m.pk>sm[0].pk and m.reference in recs]
        line=SaleLine.objects.select_related("day","product_size__product__brand",
                     "product_size__size").filter(pk=pk).first()
        identity={"sale_id":pk,"date":line.day.date if line else None,
                  "code":line.product_size.product.code if line else None,
                  "brand":line.product_size.product.brand.name if line else None,
                  "size":line.product_size.size.name if line else sm[0].size.name,
                  "packs":line.quantity if line else None,
                  "applied":line.inventory_applied_quantity if line else None,
                  "marker":bool((line.report_edit_data or {}).get("color_swap_v172")) if line else None}
        if not after:
            counts["no_later_recalc"]+=1
            emit("NO_LATER_RECALC",identity)
            continue
        counts["matched_later_recalc"]+=1
        emit("CANDIDATE",identity)
        prior=Counter(); ledger=Counter()
        for m in events:
            ledger[key(m)]+=m.delta
            if m.pk<sm[0].pk: prior[key(m)]+=m.delta
        emit("BEFORE_FIRST_SWAP_LEDGER",cells(prior))
        for m in events:
            if m.pk>=sm[0].pk: emit("MOVEMENT",row(m))
        # Compare each recalc block with the swap movements since previous recalc.
        # This highlights exact numerical offsets, NOT actual packed-color evidence.
        pending=Counter(); i=0
        while i<len(events):
            m=events[i]
            if m.reference==ref+":color-swap-v172":
                pending[key(m)]+=m.delta
            if m.reference in recs:
                start=m.pk; net=Counter()
                while i<len(events) and events[i].reference in recs:
                    x=events[i]; net[key(x)]+=x.delta; i+=1
                while i<len(events) and events[i].reference in {
                          ref,ref+":replacement",ref+":variant",alt,alt+":replacement"}:
                    x=events[i]; net[key(x)]+=x.delta; i+=1
                if any(pending.values()):
                    offset={k:(1 if v>0 else -1)*min(abs(v),abs(net[k]))
                            for k,v in pending.items() if v*net[k]<0}
                    label="OFFSET_REQUIRES_PHYSICAL_CONFIRMATION" if offset else "RECALC_WITHOUT_MATCHING_OFFSET"
                    counts[label]+=1
                    emit(label,{"sale_id":pk,"recalc_start_id":start,
                               "preceding_swap_delta":cells(pending),
                               "recalc_net_delta":cells(net),
                               "opposite_delta_for_review_only":cells(offset)})
                pending=Counter()
                continue
            i+=1
        allocations=[]; shortages=[]; allocated=Counter()
        if line:
            stock_brand = (Brand.objects.filter(name="دارما").first()
                           if line.product_size.product.brand.name=="انبارش"
                           else line.product_size.product.brand)
            size=line.product_size.size
            for a in line.allocations.select_related("color","location").order_by("id"):
                allocations.append(dict(id=a.pk,color=a.color.name,color_id=a.color_id,
                                        location=a.location.key,qty=a.qty,replacement=a.is_replacement))
                if stock_brand:
                    allocated[(stock_brand.name,size.name,a.location.key,a.color.name,
                               stock_brand.pk,size.pk,a.location_id,a.color_id)]+=a.qty
            for s in line.shortages.select_related("source_color","target_color").order_by("id"):
                shortages.append(dict(id=s.pk,source=s.source_color.name,qty=s.qty,
                                    resolved=s.resolved,target=s.target_color.name if s.target_color else None))
        emit("CURRENT_ALLOCATIONS",allocations)
        emit("CURRENT_SHORTAGES",shortages)
        emit("ROW_LEDGER_NET",cells(ledger))
        if line:
            discrepancy=ledger.copy()
            discrepancy.update(allocated)
            emit("LEDGER_VS_CURRENT_ALLOCATION",{
                "difference":cells(discrepancy),
                "note":"Numerical discrepancy only; ledger may be incomplete on historical rows."})
        # A later stock recount could already have corrected the physical stock.
        # Show non-sale adjustment entries for the exact touched cells.
        adjustment_ids=set()
        for k in sorted({key(m) for m in events if m.pk>=sm[0].pk}):
            for m in M.objects.filter(pk__gt=after[0].pk,movement_type=M.ADJUST,
                     brand_id=k[4],size_id=k[5],location_id=k[6],color_id=k[7]).exclude(
                     Q(reference__startswith="sale:")|Q(reference__startswith="anbaresh-sale:")
                     ).select_related("brand","size","location","color").order_by("id"):
                if m.pk not in adjustment_ids:
                    adjustment_ids.add(m.pk)
                    emit("LATER_OTHER_ADJUSTMENT",row(m))
        emit("CURRENT_STOCK",[
            dict(brand=k[0],size=k[1],location=k[2],color=k[3],
                 qty=StockBalance.objects.filter(brand_id=k[4],size_id=k[5],
                      location_id=k[6],color_id=k[7]).values_list("qty",flat=True).first())
            for k in sorted({key(m) for m in events if m.pk>=sm[0].pk})])
        emit("CLASSIFICATION","DELETED_OR_ZERO_CHECK_HISTORY" if not line or not line.quantity else
             "MOVEMENT_HISTORY_ONLY; PHYSICAL_PACK_AND_ANY_LATER_MANUAL_ADJUSTMENT_REQUIRE_CONFIRMATION")
    emit("SUMMARY",dict(counts))
    emit("READ_ONLY",True)

if __name__=="__main__":
    audit()
