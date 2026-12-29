from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
import os

from django.contrib.auth.decorators import login_required
from django.db.models import Sum
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from .assistant_plan import elastic_plan, normal
from .forecast179 import estimate as rates, timeline
from .assistant_orders179 import inputs
from .brand_colors import norm, LEGACY_MATERIAL_COLORS
from .dateutils import format_jalali
from .material_report_v23 import DARMA_OUTPUT_SIZES, BASE_LABELS, LEGACY_OUTPUT_LABELS
from .models import (SaleLine, SaleAllocation, StockBalance, DiaGallerySale, TapsiOrderItem,
                     TapsiStockAllocation, MaterialReportBlock, RawMaterialStock, Color)

TZ = ZoneInfo("Asia/Tehran")
CHANNELS = ("دارما", "انبارش")
STAMP = Path("/tmp/darma-assistant-v176/last")


def sales(today):
    packs, pieces = defaultdict(Counter), defaultdict(Counter)
    for model, prefix, code in ((SaleLine, "", "product_size__product__code"),
                                (TapsiOrderItem, "order__", "product_size__product__code")):
        day = prefix + "day__date"
        rows = model.objects.filter(product_size__product__brand__name__in=CHANNELS,
            quantity__gt=0, **{day+"__lte": today}).order_by().values(day, code).annotate(n=Sum("quantity"))
        for r in rows:
            packs[r[day]][r[code]] += r["n"]
            pieces[r[day]]  # keep days with incomplete allocations in the time axis
    sources = (
        (SaleAllocation.objects.filter(sale_line__product_size__product__brand__name__in=CHANNELS,
            sale_line__quantity__gt=0), "sale_line__day__date", "sale_line__product_size__size__name", "qty"),
        (DiaGallerySale.objects.all(), "day__date", "size__name", "quantity"),
        (TapsiStockAllocation.objects.filter(brand__name="دارما"), "item__order__day__date", "size__name", "quantity"),
    )
    for qs, day, size, field in sources:
        for r in qs.filter(**{day+"__lte":today}).order_by().values(day, size, "color__name").annotate(n=Sum(field)):
            pieces[r[day]][(r["color__name"], r[size])] += r["n"]
    return packs, pieces


def materials(today, colors):
    labels = {**dict(LEGACY_MATERIAL_COLORS), **LEGACY_OUTPUT_LABELS, **BASE_LABELS}
    labels.update({f"color:{pk}": name for pk, name in colors.items()})
    canon = {norm(name): name for name in colors.values()}
    def label(key, title=""):
        name = labels.get(key) or title or key
        return canon.get(norm(name), name)
    fabric, lots = defaultdict(Counter), defaultdict(list)
    rubber, use = Counter(), defaultdict(Counter)
    for r in RawMaterialStock.objects.filter(active=True).values(
            "kind","material_key","title","location","quantity","variant","unit"):
        key = r["material_key"]
        name = label(key, r["title"])
        if key:
            labels.setdefault(key, name)
        qty = float(r["quantity"])
        if r["kind"] == "fabric":
            fabric[name][r["location"]] += qty
        elif r["kind"] == "elastic" and r["variant"] in ("16","25"):
            rubber[name, r["variant"]] += qty
    # Reserve entered weights that have not yet been subtracted from raw stock.
    blocks = MaterialReportBlock.objects.filter(brand__name="دارما", date__lte=today).prefetch_related(
        "stock_consumptions", "output_applications").order_by("-date","-pk")
    for block in blocks:
        used, applied = Counter(), Counter()
        for rec in block.stock_consumptions.all():
            if rec.kind == "elastic" and rec.variant in ("16","25"):
                use[block.date][label(rec.material_key), rec.variant] += float(rec.quantity)
            elif rec.kind == "fabric":
                used[rec.material_key] += float(rec.quantity)
        for rec in block.output_applications.all():
            applied[rec.model_key] += rec.quantity
        for key, raw in (block.input_data or {}).items():
            if key.startswith("_") or not isinstance(raw, dict):
                continue
            name = label(key)
            cut = int(number(raw.get("cut")))
            weight = number(raw.get("weight"))
            out = (block.output_data or {}).get(key) or {}
            entered = sum(int(number(out.get(k))) for k, _ in DARMA_OUTPUT_SIZES)
            left = cut - max(entered, applied[key])
            unposted = max(0, weight - used[key])
            if unposted > .0001:
                fabric[name]["tailor"] -= unposted
                fabric[name]["check"] = 1
            if entered > applied[key] or (weight and not cut):
                fabric[name]["check"] = 1
            if left > 0:
                lots[name].append(dict(code=raw.get("fabric_code") or f"صورت {block.pk}",
                                       left=left, date=format_jalali(block.date)))
    for row in fabric.values():
        for key in ("tailor", "warehouse", "depot"):
            row[key] = max(0, round(row[key], 3))
    return fabric, lots, rubber, use


def number(value):
    try:
        return max(0, float(str(value or 0).replace(",", "").replace("٫",".")))
    except ValueError:
        return 0


def build(today=None, days=3, view="urgent", search=""):
    today = today or datetime.now(TZ).date()
    packs, pieces = sales(today)
    daily, count = rates(pieces, today)
    pack_rates, pack_days = rates(packs, today)
    cells,booked,dk = inputs(today)
    mode = "both"
    rows = timeline(cells,daily,booked,days,mode)
    fabric, lots, rubber, use = materials(today, dict(Color.objects.values_list("pk", "name")))
    days_labels = ["امروز","فردا","پس‌فردا"] + [f"{i} روز دیگر" for i in range(3,8)]
    def label(n):
        return days_labels[n] if n is not None else "بیش از ۷ روز"
    grouped = {}
    for r in rows:
        c = r["color"]
        r.update(deadline=label(r["due"]) if r["due"]!=99 else "—", office_date=label(r["empty"]),
                 supply_date=label(r["out"]), lots=lots.get(c,[]))
        raw = fabric.get(c,{})
        r["fabric"] = raw
        r["next"] = ("پیگیری خیاط" if r["lots"] else "هماهنگی برش" if raw.get("tailor")
            else "ارسال پارچه" if raw.get("warehouse") or raw.get("depot")
            else "بررسی پارچه" if raw.get("check") or not fabric else "بررسی خرید")
        if r["due"]<=days:
            grouped.setdefault(c,dict(color=c,items=[],left=sum(x["left"] for x in r["lots"])))["items"].append(r)
    risks = list(grouped.values())
    categories = [("urgent","ناموجودها"),("move","انتقال به دفتر"),("make","تأمین"),("all","همه")]
    def show(k,r):
        return {"urgent":r["missing"],"move":r["transfer"]>0,
                "make":r["risk"] and r["due"]<=days,"all":True}[k]
    if view not in dict(categories):
        view="urgent"
    if search:
        rows=[r for r in rows if (norm(search)==norm(r["size"]) if search.upper() in ("M","L","XL","XXL","3XL","4XL") else norm(search) in norm(r["color"]+" "+r["size"]))]
    tabs = [(k,t,sum(show(k,r) for r in rows)) for k,t in categories]
    visible = [r for r in rows if show(view,r)]
    if view=="urgent":
        visible.sort(key=lambda r:(r["office"],not bool(r["source"]),r["due"],r["color"],r["size"]))
    for r in visible:
        r["rail"]=list(zip(days_labels,r["seq"]))
        if r["action"]=="بدون سابقه":
            r["office_date"]=r["supply_date"]="نامشخص"
        if view=="move":
            r["action"]="انتقال"
        elif view=="make":
            r["action"]="تأمین"
            r["deadline"]=r["supply_date"]
    if view=="make":
        visible.sort(key=lambda r:r["out"])
    from .supply_v81 import read
    try:
        guard=read("assistant-guard179.json")
    except (ValueError,OSError):
        guard={}
    # A missing production log should not turn into a precise reorder deadline.
    # Batch consumption is intermittent. Use up to 90 ordinary calendar days,
    # including zero-use days, rather than a short sales window.
    use_rates, samples = Counter(), Counter()
    usage_days = 0
    day = today - timedelta(days=1)
    first = min(use, default=today)
    while day >= first and usage_days < 90:
        if normal(day):
            usage_days += 1
            for key, amount in use.get(day, {}).items():
                if amount > 0:
                    use_rates[key] += amount
                    samples[key] += 1
        day -= timedelta(days=1)
    use_rates = {k:v / usage_days for k,v in use_rates.items() if usage_days >= 7}
    lead = max(0, int(os.environ.get("DARMA_ELASTIC_LEAD_DAYS", "7")))
    elastic = elastic_plan(rubber, {k:v for k,v in use_rates.items() if samples[k]>=2}, today, lead)
    for r in elastic:
        r["when"] = format_jalali(r["order"]) if r["order"] else ""
    totals, promo = Counter(), Counter()
    for d, data in packs.items():
        if d < today:
            (totals if normal(d) else promo).update(data)
    codes = sorted(set(totals) | set(promo), key=lambda k: -pack_rates.get(k, 0))
    pack_rows = [(k, pack_rates.get(k, 0), totals[k] / max(1, pack_days), promo[k]) for k in codes]
    return dict(visible=visible,dk=dk,guard=guard,days=days,day_options=[1,2,3,4,5,6,7],
        tabs=tabs,view=view,search=search,labels=days_labels[:days+1],mode=mode,
        today_j=format_jalali(today), risks=risks, count=count, lead=lead,
        elastic=elastic, alerts=[r for r in elastic if r["urgent"]], packs=pack_rows,
        has_demand=bool(daily), has_materials=bool(fabric or rubber),
        missing_elastic=[w for w in ("16","25") if not any(r["width"]==w and r["when"] for r in elastic)])


@login_required
@require_GET
@never_cache
def assistant(request):
    n=request.GET.get("days","3")
    days=int(n) if n in list("1234567") else 3
    data=build(days=days,view=request.GET.get("view","urgent"),search=request.GET.get("q","").strip()[:64])
    return render(request,"core/assistant_v176.html",data)
