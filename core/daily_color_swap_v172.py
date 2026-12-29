"""Change the physical color of an already applied daily sale, not its price."""
from collections import defaultdict
from copy import deepcopy
from hashlib import sha256
import json

from django.contrib.auth.decorators import login_required
from django.core import signing
from django.db import transaction
from django.db.models import Q
from django.http import JsonResponse
from django.views.decorators.http import require_POST

from .brand_colors import colors_for_brand
from .daily_sale_edit_v160 import color_prices, variable
from .finance import base_sale_line_metrics, sale_line_metrics
from .final_services import _record_stock, _stock
from .models import (Brand, InventoryMovement, SaleDay, SaleLine, SaleShortage,
                     StockLocation)

SALT = "daily-sale-color-swap-v172"


def _brand(line):
    brand = line.product_size.product.brand
    return Brand.objects.get(name="دارما") if brand.name == "انبارش" else brand


def _fingerprint(line, allocations):
    state = [line.quantity, line.inventory_applied_quantity, line.sale_price,
             line.report_edit_data,
             sorted([a.pk, a.color_id, a.location_id, a.qty, a.is_replacement]
                    for a in allocations)]
    return sha256(json.dumps(state, sort_keys=True).encode()).hexdigest()


def _exact(line, allocations, shorts):
    return (line.quantity > 0 and line.inventory_applied_quantity == line.quantity
            and bool(allocations) and all(a.qty > 0 for a in allocations)
            and sum(a.qty for a in allocations) == shorts)


def attach_choices(rows, user_id):
    """Decorate existing chips only when stock was actually applied."""
    choices = {}
    for row in rows:
        line = row["line"]
        allocations = list(line.allocations.all())
        if (row["color_source"] != "allocation" or row.get("edit_error")
                or row.get("color_mismatch") or not _exact(line, allocations, row["color_total"])):
            continue
        brand = _brand(line)
        if brand.pk not in choices:
            choices[brand.pk] = list(colors_for_brand(brand))
        if not choices[brand.pk]:
            continue
        ids = {a.color.name: a.color_id for a in allocations}
        token = signing.dumps([user_id, line.pk, _fingerprint(line, allocations)], salt=SALT)
        for chip in row["colors"]:
            source = row.get("color_id") or ids.get(chip["name"])
            if not source:
                continue
            options = [c for c in choices[brand.pk] if c.pk != source]
            if options:
                chip.update(swap_source=source, swap_options=options, swap_token=token)


def _move_financial_color(line, data, source, target, allocations):
    # Variable-color rows store historical per-color prices. Move the historical
    # amount with the physical correction, rather than repricing the order.
    colors = color_prices(line, base_sale_line_metrics(line), allocations)
    old_key, new_key = str(source), str(target)
    old = colors.pop(old_key)
    manual = data.get("manual") or {}
    if new_key in colors:
        current = colors[new_key]
        if (old["price"], old["fee"]) != (current["price"], current["fee"]) or (
                old_key in manual or new_key in manual):
            raise ValueError("این دو رنگ قیمت یا مبلغ دستی متفاوت دارند؛ ادغام خودکار امن نیست.")
        current["quantity"] += old["quantity"]
    else:
        colors[new_key] = old
        if old_key in manual:
            manual[new_key] = manual.pop(old_key)
    data["colors"] = {key: {k: int(v[k]) for k in ("quantity", "price", "fee")}
                      for key, v in colors.items()}
    if manual:
        data["manual"] = manual


@transaction.atomic
def swap(line_id, source, target, expected):
    day_id = SaleLine.objects.only("day_id").get(pk=line_id).day_id
    SaleDay.objects.select_for_update().get(pk=day_id)
    line = SaleLine.objects.select_for_update().select_related(
        "day", "product_size__product__brand", "product_size__size").get(pk=line_id)
    allocations = list(line.allocations.select_related("color", "location")
                       .select_for_update().order_by("pk"))
    if _fingerprint(line, allocations) != expected:
        raise ValueError("صورت فروش تغییر کرده؛ صفحه را تازه کن.")
    before = sale_line_metrics(line)
    if not _exact(line, allocations, before["shorts"]):
        raise ValueError("گردش دقیق رنگ‌های این فروش کامل نیست.")
    selected = [a for a in allocations if a.color_id == source]
    if not selected:
        raise ValueError("این رنگ در فروش ثبت نشده است.")
    if source == target:
        return 0
    brand = _brand(line)
    new_color = colors_for_brand(brand).filter(pk=target).first()
    if not new_color:
        raise ValueError("این رنگ برای موجودی برند تعریف نشده است.")
    data = deepcopy(line.report_edit_data or {})
    if variable(line):
        _move_financial_color(line, data, source, target, allocations)
    data["edited"] = True
    data["color_swap_v172"] = True
    size = line.product_size.size
    old_color = selected[0].color
    locations = {}
    amounts = defaultdict(int)
    for a in selected:
        locations[a.location_id] = a.location
        amounts[a.location_id] += a.qty
    # Lock the exact affected cells in a consistent order before applying any
    # changes. A correction never transfers stock between warehouses.
    balances = {}
    for color in sorted([old_color, new_color], key=lambda c: c.pk):
        for location_id in sorted(locations):
            balances[color.pk, location_id] = _stock(
                brand=brand, size=size, color=color, location=locations[location_id])
    for location_id, qty in amounts.items():
        key = locations[location_id].key
        daily_source = key == StockLocation.HOME or (
            key == StockLocation.OFFICE and line.product_size.product.brand.name == "دارما")
        if not daily_source and balances[target, location_id].qty < qty:
            raise ValueError("موجودی رنگ جدید در محل همین فروش کافی نیست.")
    shortage = 0
    ref = f"sale:{line.pk}:color-swap-v172"
    for location_id, qty in amounts.items():
        for color, delta in ((old_color, qty), (new_color, -qty)):
            balance = balances[color.pk, location_id]
            if delta < 0:
                shortage += max(0, qty - max(0, balance.qty))
            balance.qty += delta
            balance.save(update_fields=["qty"])
            _record_stock(movement_type=InventoryMovement.ADJUST if delta > 0 else InventoryMovement.SALE,
                          brand=brand, size=size, color=color, location=locations[location_id],
                          delta=delta, reference=ref)
    # Move every piece represented by the clicked (aggregated) chip. Keep
    # unaffected allocations and their replacement flags exactly as they were.
    line.allocations.filter(pk__in=[a.pk for a in selected]).update(
        color=new_color, is_replacement=False)
    obsolete = Q(target_color_id=source) | Q(source_color_id=source, target_color__isnull=True)
    line.shortages.filter(obsolete).delete()
    line.replacements.filter(obsolete).delete()
    if shortage:
        SaleShortage.objects.create(sale_line=line, source_color=new_color, qty=shortage)
    line.report_edit_data = data
    line.save(update_fields=["report_edit_data"])
    if (sale_line_metrics(line) != before
            or sum(line.allocations.values_list("qty", flat=True)) != before["shorts"]):
        raise ValueError("کنترل نهایی تعداد یا مبالغ موفق نبود؛ تغییر ذخیره نشد.")
    return sum(amounts.values())


@login_required
@require_POST
def edit(request, line_id):
    try:
        user_id, token_line, expected = signing.loads(
            request.POST.get("token", ""), salt=SALT, max_age=43200)
        if (user_id, token_line) != (request.user.pk, line_id):
            raise ValueError("این انتخاب متعلق به این ردیف نیست.")
        source, target = (int(request.POST.get(key, "")) for key in ("source", "target"))
        changed = swap(line_id, source, target, expected)
        return JsonResponse({"ok": True, "pieces": changed})
    except signing.BadSignature:
        return JsonResponse({"ok": False, "error": "صفحه را تازه کن و دوباره رنگ را انتخاب کن."}, status=409)
    except (ValueError, SaleLine.DoesNotExist, Brand.DoesNotExist) as exc:
        return JsonResponse({"ok": False, "error": str(exc)}, status=400)
