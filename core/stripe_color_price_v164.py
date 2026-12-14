"""Date-effective, per-color Digikala sale prices for rahrah-01 only."""
from datetime import date
from django.db import transaction
from .models import SaleDay, SaleLine, SaleSnapshot
from .finance import base_sale_line_metrics, sale_line_metrics, digikala_fee_for_unit
from .finance_excel_v9 import sync_sale_receivable

START = date(2026, 12, 6)  # 1405/09/15 inclusive
MARKER = "stripe_price_v164"
PRICES = {"سرمه‌ای": 250000, "مشکی": 250000, "طوسی": 180000, "قرمز": 180000}

def applies(line):
    p = line.product_size.product
    return p.brand.name == "دارما" and p.code == "rahrah-01" and line.day.date >= START

def automatic_only(line):
    data = line.report_edit_data or {}
    return (applies(line) and data.get(MARKER) is True
            and set(data) == {MARKER, "colors"})

def set_color_prices(line):
    """Caller holds day lock. Never mutate inventory, quantity, or COGS."""
    if not applies(line):
        return False
    from .daily_sale_edit_v160 import color_prices, pack
    data = dict(line.report_edit_data or {})
    old = dict(data)
    if line.quantity > 0:
        base = base_sale_line_metrics(line)
        if pack(line, base) != 1:
            raise ValueError(f"rahrah-01 line {line.pk}: expected single-piece pack")
        # On an authorized reimport only automatic price data is cleared first.
        colors = color_prices(line, base)
        if not colors:
            raise ValueError(f"rahrah-01 line {line.pk}: missing color allocations")
        new = {}
        for key, row in colors.items():
            price = PRICES.get(row["color"])
            if price is None:
                raise ValueError(f"rahrah-01 line {line.pk}: unknown color {row['color']}")
            new[key] = {"quantity": row["quantity"], "price": price,
                        "fee": digikala_fee_for_unit(price, line.day.date,
                            product_code="rahrah-01", brand_name="دارما", pack_qty=1)}
        # Keep any explicitly entered COGS; price-dependent manual financial
        # overrides are superseded by the user's new color-price rule.
        manual = data.get("manual") or {}
        if set(manual) - set(new):
            raise ValueError(f"rahrah-01 line {line.pk}: unknown manual color")
        costs = {k: {"cogs": v["cogs"]} for k, v in manual.items() if "cogs" in v}
        if costs:
            data["manual"] = costs
        else:
            data.pop("manual", None)
        data["colors"] = new
        data[MARKER] = True
        # Preserve historical cost of legacy unsnapshotted sales.
        if not SaleSnapshot.objects.filter(sale_line=line).exists():
            SaleSnapshot.objects.create(sale_line=line, pack_qty=1,
                unit_cost=base["cogs"] // line.quantity,
                digikala_fee_unit=base["digikala_fee"] // line.quantity)
    else:
        if not automatic_only(line):
            return False
        data = {}
    if data == old:
        return False
    line.report_edit_data = data
    line.save(update_fields=["report_edit_data"])
    return True

@transaction.atomic
def backfill(*, apply=False):
    """Atomic across all affected dates; preview rolls back even ledger writes."""
    ids = list(SaleDay.objects.filter(date__gte=START, lines__quantity__gt=0,
        lines__product_size__product__brand__name="دارما",
        lines__product_size__product__code="rahrah-01").distinct().order_by("pk").values_list("pk", flat=True))
    list(SaleDay.objects.select_for_update().filter(pk__in=ids).order_by("pk"))
    rows = SaleLine.objects.select_for_update().filter(day_id__in=ids, quantity__gt=0,
        product_size__product__brand__name="دارما", product_size__product__code="rahrah-01"
    ).select_related("day", "product_size__product__brand", "product_size__size").order_by("day__date", "pk")
    results = []
    for line in rows:
        before = sale_line_metrics(line)
        changed = set_color_prices(line)
        after = sale_line_metrics(line)
        if before["cogs"] != after["cogs"] or before["packs"] != after["packs"]:
            raise ValueError(f"rahrah-01 line {line.pk}: unexpected cost/quantity change")
        if changed:
            sync_sale_receivable(line)
        results.append({"day": line.day.date, "line": line.pk, "size": line.product_size.size.name,
            "quantity": line.quantity, "before": before["gross"], "after": after["gross"],
            "fee_delta": after["digikala_fee"]-before["digikala_fee"],
            "profit_delta": after["profit"]-before["profit"], "changed": changed,
            "colors": line.report_edit_data.get("colors", {})})
    if not apply:
        transaction.set_rollback(True)
    return results
