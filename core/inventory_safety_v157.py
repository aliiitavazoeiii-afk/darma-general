"""Two-step absolute stock corrections. The signed preview is bound to the exact cells and counts."""
from django.core import signing
from django.db import transaction
from django.shortcuts import render
from . import inventory_operations_v15 as v15
from .models import StockBalance
from .dateutils import format_jalali

SALT = "darma-stock-preview-v157"

def _current(brand, size, color, location):
    return StockBalance.objects.filter(brand=brand, size=size, color=color, location=location).values_list("qty", flat=True).first() or 0

def preview(request, *, brand, size, location, targets, adjustment_date):
    if not targets:
        raise ValueError("حداقل یک مقدار وارد کن.")
    rows = [{"color": color.name, "id": color.pk,
             "before": _current(brand, size, color, location), "after": target}
            for color, target in targets]
    for row in rows:
        row["delta"] = row["after"] - row["before"]
    token = signing.dumps({"user": request.user.pk, "brand": brand.pk,
        "size": size.pk, "location": location.pk, "date": adjustment_date.isoformat(),
        "rows": [[row["id"], row["before"], row["after"]] for row in rows]}, salt=SALT)
    return render(request, "core/inventory_adjust_preview_v157.html", {
        "brand": brand, "size": size, "location": location, "rows": rows,
        "date_j": format_jalali(adjustment_date), "token": token,
        "increase": sum(max(0, row["delta"]) for row in rows),
        "decrease": sum(max(0, -row["delta"]) for row in rows),
        "danger": any(row["before"] > 0 and row["after"] * 2 <= row["before"] for row in rows),
    })

@transaction.atomic
def confirm(request):
    if request.POST.get("reviewed") != "yes":
        raise ValueError("ابتدا بررسی اعداد را تأیید کن.")
    from datetime import date
    from .models import Brand, Size, StockLocation, Color
    from .brand_colors import colors_for_brand
    try:
        data = signing.loads(request.POST.get("preview_token", ""), salt=SALT, max_age=600)
    except signing.BadSignature as exc:
        raise ValueError("پیش‌نمایش نامعتبر یا منقضی است؛ دوباره شمارش را وارد کن.") from exc
    if data["user"] != request.user.pk:
        raise ValueError("پیش‌نمایش متعلق به این کاربر نیست.")
    brand = Brand.objects.get(pk=data["brand"], active=True, name__in=v15.INVENTORY_BRANDS)
    size = Size.objects.get(pk=data["size"])
    location = StockLocation.objects.get(pk=data["location"])
    if (brand.name == "Novani" and location.key != StockLocation.HOME) or (brand.name != "دارما" and location.key == StockLocation.OFFICE):
        raise ValueError("محل موجودی نامعتبر است.")
    allowed = set(colors_for_brand(brand).values_list("pk", flat=True))
    targets = []
    for color_id, before, after in sorted(data["rows"]):
        if color_id not in allowed or after < 0:
            raise ValueError("رنگ یا مقدار نامعتبر است.")
        color = Color.objects.get(pk=color_id)
        bal, _ = StockBalance.objects.get_or_create(brand=brand, size=size, color=color, location=location, defaults={"qty": 0})
        bal = StockBalance.objects.select_for_update().get(pk=bal.pk)
        if bal.qty != before:
            raise ValueError(f"موجودی {color.name} بعد از پیش‌نمایش تغییر کرده؛ هیچ اصلاحی ثبت نشد. دوباره بررسی کن.")
        targets.append((color, after))
    return v15._bulk_set_inventory_targets(adjustment_date=date.fromisoformat(data["date"]),
        brand=brand, size=size, location=location, color_targets=targets)
