"""Resolve a shortage on a color-corrected fixed pack using exact deltas.

Never reconstruct historical allocations from the current product composition.
Caller holds the sale day, line and shortage locks in that order.
"""
from .brand_colors import colors_for_brand
from .daily_sale_edit_v160 import variable
from .finance import sale_line_metrics
from .final_services import _record_stock, _stock
from .models import Brand, InventoryMovement, SaleAllocation, SaleShortage, StockLocation


def resolve_edited_fixed(line, shortage, target_color, keep_negative):
    if variable(line):
        raise ValueError("کسری مدل تک‌رنگ باید از صورت فروش تفکیکی اصلاح شود.")
    if shortage.resolved:
        raise ValueError("این کسری قبلاً رفع شده است؛ صفحه را تازه کن.")
    before = sale_line_metrics(line)
    allocations = list(line.allocations.select_related("color", "location")
                       .select_for_update().order_by("pk"))
    if (line.quantity <= 0 or line.inventory_applied_quantity != line.quantity
            or not allocations or any(a.qty <= 0 for a in allocations)
            or sum(a.qty for a in allocations) != before["shorts"]):
        raise ValueError("گردش دقیق این فروش کامل نیست؛ رفع کسری متوقف شد.")
    source = shortage.source_color
    qty = int(shortage.qty)
    selected = [a for a in allocations if a.color_id == source.pk
                and a.location.key == StockLocation.HOME]
    # Legacy shortage rows represent negative HOME stock, not a transfer.
    outstanding = sum(line.shortages.filter(source_color=source, resolved=False)
                      .values_list("qty", flat=True))
    if qty <= 0 or outstanding > sum(a.qty for a in selected):
        raise ValueError("تعداد کسری با گردش واقعی رنگ در خانه همخوان نیست.")
    if keep_negative:
        if target_color is not None:
            raise ValueError("گزینه رفع کسری معتبر نیست.")
        shortage.resolved = True
        shortage.target_color = None
        shortage.save(update_fields=["resolved", "target_color"])
        return {"shortages": list(line.shortages.filter(resolved=False)), "transferred": 0}
    brand = line.product_size.product.brand
    if brand.name == "انبارش":
        brand = Brand.objects.get(name="دارما")
    if (target_color is None or target_color.pk == source.pk
            or not colors_for_brand(brand).filter(pk=target_color.pk).exists()):
        raise ValueError("رنگ جایگزین معتبر برای موجودی همین برند انتخاب کن.")
    location = selected[0].location
    size = line.product_size.size
    balances = {c.pk: _stock(brand=brand, size=size, color=c, location=location)
                for c in sorted([source, target_color], key=lambda c: c.pk)}
    missing = max(0, qty - max(0, int(balances[target_color.pk].qty)))
    ref = f"sale:{line.pk}:shortage-resolve-v173:{shortage.pk}"
    for color, delta in ((source, qty), (target_color, -qty)):
        balance = balances[color.pk]
        balance.qty += delta
        balance.save(update_fields=["qty"])
        _record_stock(movement_type=InventoryMovement.ADJUST if delta>0 else InventoryMovement.SALE,
                      brand=brand, size=size, color=color, location=location,
                      delta=delta, reference=ref)
    remaining = qty
    for a in selected:
        take = min(remaining, a.qty)
        if take == a.qty:
            a.delete()
        else:
            a.qty -= take
            a.save(update_fields=["qty"])
        remaining -= take
        if not remaining:
            break
    if remaining:
        raise ValueError("تعداد جایگزینی با گردش واقعی همخوان نیست.")
    SaleAllocation.objects.create(sale_line=line, color=target_color,
                                  location=location, qty=qty, is_replacement=True)
    shortage.resolved = True
    shortage.target_color = target_color
    shortage.save(update_fields=["resolved", "target_color"])
    if missing:
        SaleShortage.objects.create(sale_line=line, source_color=target_color, qty=missing)
    if (sale_line_metrics(line) != before
            or sum(line.allocations.values_list("qty", flat=True)) != before["shorts"]):
        raise ValueError("کنترل تعداد یا مبلغ ناموفق بود؛ رفع کسری ذخیره نشد.")
    return {"shortages": list(line.shortages.filter(resolved=False)), "transferred": 0}
