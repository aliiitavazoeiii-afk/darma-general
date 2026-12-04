"""Exact historical allocation deltas; preserve original cost snapshots."""
from collections import defaultdict
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core import signing
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods
from .dateutils import format_jalali
from .finance import sale_line_metrics, digikala_fee_for_unit
from .finance_excel_v9 import sync_sale_receivable
from .final_services import _stock, _record_stock
from .models import (Brand, Color, SaleDay, SaleLine, SaleAllocation, SaleShortage,
                     SaleSnapshot, StockLocation, InventoryMovement)
from .variant_sale_v12 import is_variable_color_product_code

SALT = "daily-sale-edit-v160"

def variable(line):
    p = line.product_size.product
    return p.brand.name == "دارما" and is_variable_color_product_code(p.code)

def pack(line, metrics=None):
    if line.quantity:
        m = metrics or sale_line_metrics(line)
        return int(m["shorts"]) // int(line.quantity)
    return int(line.product_size.product.pack_qty or 0)

def fee(line, price, pack_qty):
    p = line.product_size.product
    return digikala_fee_for_unit(price, line.day.date, product_code=p.code,
                               brand_name=p.brand.name, pack_qty=pack_qty)

def _allocations(line):
    return list(line.allocations.select_related("color", "location").order_by("id"))

def _groups(allocations):
    groups = defaultdict(list)
    for a in allocations:
        groups[(a.color_id, a.location_id, bool(a.is_replacement))].append(a)
    return groups

def _validate_exact(line, allocations, pack_qty):
    if not pack_qty or line.inventory_applied_quantity != line.quantity:
        raise ValueError("تعداد اعمال‌شده موجودی با تعداد فروش برابر نیست؛ اصلاح تعداد متوقف شد.")
    if sum(int(a.qty) for a in allocations) != int(line.quantity)*pack_qty:
        raise ValueError("گردش دقیق رنگ‌های این فروش کامل نیست؛ اصلاح تعداد متوقف شد.")

def color_prices(line, metrics=None, allocations=None):
    """Infer original prices only from the actual old line and allocations."""
    if not variable(line):
        return {}
    m = metrics or sale_line_metrics(line)
    qty = int(line.quantity)
    if qty <= 0:
        return {}
    pack_qty = pack(line,m)
    allocations = _allocations(line) if allocations is None else allocations
    _validate_exact(line, allocations, pack_qty)
    groups = defaultdict(int)
    names = {}
    for a in allocations:
        if a.is_replacement or a.location.key != StockLocation.HOME:
            raise ValueError("این فروش رنگی گردش جایگزین یا محل نامعمول دارد؛ تفکیک امن ممکن نیست.")
        groups[a.color_id] += int(a.qty)
        if line.product_size.product.code == "rahrah-01":
            names[a.color_id] = {"راه راه":"سرمه‌ای", "راه راه مشکی":"مشکی",
                "راه راه طوسی":"طوسی", "راه راه قرمز":"قرمز"}.get(a.color.name,a.color.name)
        else:
            names[a.color_id] = a.color.name
    saved = (line.report_edit_data or {}).get("colors") or {}
    if saved and set(saved) != {str(k) for k in groups}:
        raise ValueError("رنگ‌های ثبت‌شده با Allocation فروش همخوان نیست.")
    out = {}
    for color_id, pieces in sorted(groups.items()):
        if pieces % pack_qty:
            raise ValueError("تعداد رنگ با تعداد هر بسته همخوان نیست.")
        count = pieces // pack_qty
        if not count:
            continue
        row = saved.get(str(color_id)) or {"quantity":count, "price":int(line.sale_price),
                                          "fee":int(m["digikala_fee"])//qty}
        if int(row["quantity"]) != count:
            raise ValueError("تعداد رنگ در سند قیمت و موجودی متفاوت است.")
        out[str(color_id)] = {"quantity":count, "price":int(row["price"]), "fee":int(row["fee"]),
                              "color":names[color_id]}
    return out

def display_rows(row):
    """Split only single-color SKUs, never the pieces inside a mixed pack."""
    line = row["line"]
    original = {**row, "price":int(line.sale_price), "color_id":0, "edit_error":""}
    if not variable(line):
        return [original]
    try:
        colors = color_prices(line, row)
    except ValueError as exc:
        return [{**original, "edit_error":str(exc)}]
    out = []
    per_pack = pack(line,row)
    per_pack_cogs = int(row["cogs"]) // int(line.quantity)
    for key,v in colors.items():
        qty,price = v["quantity"],v["price"]
        gross = qty*price
        # Canonical V155 override is retained if a future variable five-pack exists.
        from .digikala_five_pack_v155 import applies_to
        unit_fee = fee(line,price,per_pack) if applies_to(line.day.date,per_pack) else v["fee"]
        cost = qty*per_pack_cogs
        fees = qty*unit_fee
        profit = gross-cost-fees
        out.append({**row,"color_id":int(key),"price":price,"edit_error":"",
                    "colors":[{"name":v["color"],"qty":qty*per_pack,"replacement_qty":0}],
                    "packs":qty,"shorts":qty*per_pack,"gross":gross,"cogs":cost,
                    "digikala_fee":fees,"profit":profit,"margin":profit/gross*100 if gross else 0})
    return out

def _signature(line):
    return {"quantity":int(line.quantity),"price":int(line.sale_price),
            "applied":int(line.inventory_applied_quantity),
            "data":line.report_edit_data,
            "allocations":[[a.pk,a.color_id,a.location_id,int(a.qty),a.is_replacement] for a in _allocations(line)],
            "shortages":[list(v) for v in line.shortages.order_by("pk").values_list("pk","source_color_id","qty","resolved","target_color_id")],
            "metrics":sale_line_metrics(line)}

def _number(raw, title, minimum=0, maximum=2147483647):
    try:
        n = int(str(raw).strip().replace(",","").replace("٬",""))
    except (ValueError,TypeError):
        raise ValueError(f"{title} معتبر نیست.")
    if not minimum <= n <= maximum:
        raise ValueError(f"{title} خارج از محدوده است.")
    return n

def _selection(line, color_id, metrics, allocations):
    if variable(line):
        colors = color_prices(line, metrics, allocations)
        if str(color_id) not in colors:
            raise ValueError("این رنگ در فروش ثبت نشده است.")
        return colors[str(color_id)], colors
    if color_id != 0:
        raise ValueError("برای پک ثابت، فقط تعداد کل پک قابل اصلاح است.")
    return {"quantity":int(line.quantity),"price":int(line.sale_price),"color":"پک / مدل ثابت"}, {}

def _targets(line, groups, color_id, old, new, pack_qty):
    # The result contains only changed cells. Quantity-only corrections never
    # recalculate a different color or the current catalog composition.
    result = {}
    if variable(line):
        if line.shortages.filter(target_color__isnull=False).exists() or line.replacements.exists():
            raise ValueError("این فروش رنگی جایگزینی قدیمی دارد؛ برای برگشت دقیق باید بررسی شود.")
        selected = [(key,rows) for key,rows in groups.items() if key[0]==color_id]
        if len(selected)!=1:
            raise ValueError("گردش دقیق رنگ انتخاب‌شده قابل تشخیص نیست.")
        key,rows = selected[0]
        if sum(int(a.qty) for a in rows)!=old*pack_qty:
            raise ValueError("گردش رنگ با تعداد فروش همخوان نیست.")
        result[key]=new*pack_qty
        return result
    if new==0:
        return {key:0 for key in groups}
    if any(key[2] for key in groups) or line.shortages.filter(target_color__isnull=False).exists() or line.replacements.exists():
        raise ValueError("پک جایگزین رنگ دارد؛ برگشت بخشی از آن بدون تعیین رنگ واقعی امن نیست. حذف کامل ممکن است.")
    for key,rows in groups.items():
        previous=sum(int(a.qty) for a in rows)
        if previous%old:
            raise ValueError("ترکیب تاریخی هر پک یکسان نیست؛ برگشت بخشی از آن امن نیست.")
        if new>old and rows[0].location.key!=StockLocation.HOME:
            raise ValueError("افزایش فروش دارای گردش قدیمی خارج از خانه مجاز نیست.")
        result[key]=(previous//old)*new
    return result

def _apply_stock(line,groups,targets):
    stock_brand=line.product_size.product.brand
    if stock_brand.name=="انبارش":
        stock_brand=Brand.objects.get(name="دارما")
    size=line.product_size.size
    color_changes=defaultdict(int)
    new_shortage=defaultdict(int)
    for key,target in sorted(targets.items()):
        rows=groups[key]
        old=sum(int(a.qty) for a in rows)
        difference=target-old
        if not difference:
            continue
        color,location=rows[0].color,rows[0].location
        bal=_stock(brand=stock_brand,size=size,color=color,location=location)
        if difference>0:
            new_shortage[color.pk]+=max(0,difference-max(0,int(bal.qty)))
        bal.qty-=difference
        bal.save(update_fields=["qty"])
        _record_stock(movement_type=InventoryMovement.ADJUST if difference<0 else InventoryMovement.SALE,
                      brand=stock_brand,size=size,color=color,location=location,delta=-difference,
                      reference=f"sale:{line.pk}:report-edit-v160")
        color_changes[color.pk]+=difference
        if target:
            rows[0].qty=target
            rows[0].save(update_fields=["qty"])
            SaleAllocation.objects.filter(pk__in=[a.pk for a in rows[1:]]).delete()
        else:
            SaleAllocation.objects.filter(pk__in=[a.pk for a in rows]).delete()
    return color_changes,new_shortage

def _update_shortages(line, color_changes, additions):
    for color_id,difference in color_changes.items():
        rows=list(line.shortages.filter(source_color_id=color_id).order_by("id"))
        if difference<0:
            remaining=-difference
            for row in rows:
                removed=min(remaining,int(row.qty))
                if removed:
                    row.qty-=removed
                    remaining-=removed
                    if row.qty:
                        row.save(update_fields=["qty"])
                    else:
                        row.delete()
                if not remaining:
                    break
        elif additions[color_id]:
            SaleShortage.objects.create(sale_line=line,source_color_id=color_id,
                                        qty=additions[color_id],resolved=False)

@transaction.atomic
def update(line_id, color_id, quantity, price, expected=None):
    day_id=SaleLine.objects.only("day_id").get(pk=line_id).day_id
    SaleDay.objects.select_for_update().get(pk=day_id)
    line=SaleLine.objects.select_for_update().select_related("day","product_size__product__brand",
            "product_size__size").get(pk=line_id)
    if line.quantity<=0:
        raise ValueError("این ردیف دیگر فعال نیست.")
    if expected is not None and _signature(line)!=expected:
        raise ValueError("صورت فروش بعد از باز شدن فرم تغییر کرده است؛ دوباره بررسی کن.")
    quantity=_number(quantity,"تعداد")
    price=_number(price,"قیمت",1,1000000000000)
    m=sale_line_metrics(line)
    p=pack(line,m)
    allocations=_allocations(line)
    current,colors=_selection(line,color_id,m,allocations)
    old=int(current["quantity"])
    old_price=int(current["price"])
    if old==quantity and old_price==price:
        return line,False
    total=int(line.quantity)+quantity-old
    if total>2147483647 or not p or total*p>2147483647:
        raise ValueError("تعداد بیش از محدوده مجاز است.")
    if quantity!=old:
        _validate_exact(line,allocations,p)
        groups=_groups(allocations)
        targets=_targets(line,groups,color_id,old,quantity,p)
        changes,shortages=_apply_stock(line,groups,targets)
        if total==0:
            line.shortages.all().delete()
            line.replacements.all().delete()
        else:
            _update_shortages(line,changes,shortages)
            if variable(line) and quantity==0:
                line.shortages.filter(source_color_id=color_id).delete()
        line.inventory_applied_quantity=total
        if sum(line.allocations.values_list("qty",flat=True))!=total*p:
            raise ValueError("کنترل مجموع موجودی ناموفق بود؛ تمام تغییرات برگشت خورد.")
    # Preserve the old historical cost, including legacy rows without a snapshot.
    snap,_=SaleSnapshot.objects.get_or_create(sale_line=line,defaults={
        "unit_cost":int(m["cogs"])//int(m["shorts"]) if m["shorts"] else 0,
        "pack_qty":p,"digikala_fee_unit":int(m["digikala_fee"])//int(line.quantity)})
    data=dict(line.report_edit_data or {})
    data["edited"]=True
    if variable(line):
        if quantity:
            colors[str(color_id)]={"quantity":quantity,"price":price,
                "fee":fee(line,price,p) if price!=old_price else current["fee"]}
        else:
            colors.pop(str(color_id),None)
        data["colors"]={key:{k:int(v[k]) for k in ("quantity","price","fee")} for key,v in colors.items()}
    else:
        line.sale_price=price
        if old_price!=price:
            snap.digikala_fee_unit=fee(line,price,p)
            snap.save(update_fields=["digikala_fee_unit","updated_at"])
    line.quantity=total
    line.report_edit_data=data
    line.save(update_fields=["quantity","inventory_applied_quantity","sale_price","report_edit_data"])
    sync_sale_receivable(line)
    return line,True

@login_required
@require_http_methods(["GET","POST"])
def edit(request,line_id,color_id):
    line=get_object_or_404(SaleLine.objects.select_related("day","product_size__product__brand",
                    "product_size__size"),pk=line_id,quantity__gt=0)
    if request.method=="POST":
        try:
            if request.POST.get("reviewed")!="yes":
                raise ValueError("تأیید نهایی را علامت بزن.")
            token=signing.loads(request.POST.get("token",""),salt=SALT,max_age=900)
            if (token["user"],token["line"],token["color"])!=(request.user.pk,line_id,color_id):
                raise ValueError("فرم متعلق به این ردیف نیست.")
            _,changed=update(line_id,color_id,request.POST.get("quantity"),
                             request.POST.get("sale_price"),token["state"])
            messages.success(request,"تعداد، قیمت و اثر موجودی/طلب همین ردیف اصلاح شد." if changed else "تغییری ثبت نشد.")
            return redirect("daily_report",day_id=line.day_id)
        except (ValueError,signing.BadSignature,SaleLine.DoesNotExist) as exc:
            messages.error(request,str(exc))
            return redirect("daily_report",day_id=line.day_id)
    try:
        current,_=_selection(line,color_id,sale_line_metrics(line),_allocations(line))
    except ValueError as exc:
        messages.error(request,str(exc))
        return redirect("daily_report",day_id=line.day_id)
    token=signing.dumps({"user":request.user.pk,"line":line_id,"color":color_id,
                         "state":_signature(line)},salt=SALT)
    return render(request,"core/daily_sale_edit_v160.html",{"line":line,"current":current,
            "pack_qty":pack(line),"token":token,"delete":request.GET.get("delete")=="1",
            "date_j":format_jalali(line.day.date)})
