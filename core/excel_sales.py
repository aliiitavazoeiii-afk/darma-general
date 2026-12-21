from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, render
from django.views.decorators.http import require_POST

from .cost_accounting_v14 import snapshot_sale_line
from .finance_excel_v9 import sync_sale_receivable
from .sale_inventory_v19 import sync_sale_inventory_v19
from .models import Color, ProductSize, SaleDay, SaleLine, SaleShortage
from .sale_price_v60 import sale_price_for


def _int(value, default=0):
    try:
        if value in (None, ""):
            return default
        return int(str(value).replace(" ", "").replace(",", "").replace("٬", "").strip())
    except (TypeError, ValueError):
        return default


@login_required
@require_POST
@transaction.atomic
def sale_line_save(request):
    day = get_object_or_404(SaleDay.objects.select_for_update(), id=request.POST.get("day_id"))
    ps = get_object_or_404(
        ProductSize.objects.select_related("product__brand", "size"),
        id=request.POST.get("product_size_id"),
    )
    if ps.product.brand.name == "تکوین" and ps.size.name in ("3XL", "4XL"):
        return HttpResponse("این سایز برای تکوین فعال نیست.", status=400)
    if ps.product.brand.name == "Novani":
        return HttpResponse("Novani برند موجودی/تولید است و در فروش روزانه ثبت نمی‌شود.", status=400)

    qty = max(0, _int(request.POST.get("quantity")))
    price = max(0, _int(request.POST.get("sale_price"), sale_price_for(ps, day.date)))
    from .variant_sale_v12 import is_variable_color_product_code
    if ps.product.brand.name == "دارما" and is_variable_color_product_code(ps.product.code):
        return HttpResponse("رنگ این کالا از عنوان اکسل تعیین می‌شود؛ برای اصلاح از صورت فروش تفکیکی استفاده کن.",status=409)
    line, _ = SaleLine.objects.select_for_update().get_or_create(
        day=day,
        product_size=ps,
        defaults={"quantity": 0, "sale_price": price},
    )
    from .daily_sale_edit_v160 import variable
    if line.report_edit_data or variable(line):
        return HttpResponse("این مدل را از صورت فروش تفکیکی ویرایش کن؛ ثبت تجمیعی ممکن است رنگ‌ها را خراب کند.",status=409)
    line.quantity = qty
    line.sale_price = price
    line.save(update_fields=["quantity", "sale_price"])

    # V19: Anbaresh remains a separate sales/reporting brand, but its physical
    # inventory is deducted from Darma HOME/KHORSHID. All other brands keep
    # the existing inventory behavior.
    result = sync_sale_inventory_v19(line)
    snapshot_sale_line(line, ps, price)
    sync_sale_receivable(line)
    pending = list(line.shortages.filter(resolved=False).select_related("source_color"))
    return render(
        request,
        "core/_sale_saved_final.html",
        {
            "line": line,
            "pending": pending,
            "colors": Color.objects.filter(active=True),
            "result": result,
        },
    )


@login_required
@require_POST
@transaction.atomic
def shortage_resolve(request, shortage_id):
    seed = get_object_or_404(SaleShortage.objects.select_related("sale_line"),id=shortage_id)
    SaleDay.objects.select_for_update().get(pk=seed.sale_line.day_id)
    SaleLine.objects.select_for_update().get(pk=seed.sale_line_id)
    shortage = get_object_or_404(
        SaleShortage.objects.select_for_update().select_related("sale_line__product_size__product__brand", "sale_line__product_size__size"),
        id=shortage_id,
    )
    from .daily_sale_edit_v160 import variable
    line = shortage.sale_line
    corrected = bool((line.report_edit_data or {}).get("color_swap_v172"))
    if variable(line) or (line.report_edit_data and not corrected):
        return HttpResponse("برای این فروش اصلاح رنگ از صورت فروش تفکیکی انجام می‌شود.",status=409)
    choice = request.POST.get("target_color")
    keep_negative = choice == "none"
    target = None
    if choice and choice != "none":
        target = get_object_or_404(Color, id=choice)
    if corrected:
        from .final_services import resolve_shortage
        try:
            result = resolve_shortage(shortage,target_color=target,keep_negative=keep_negative)
        except (ValueError, SaleShortage.DoesNotExist) as exc:
            return HttpResponse(str(exc),status=409)
    else:
        shortage.resolved = True
        shortage.target_color = None if keep_negative else target
        shortage.save(update_fields=["resolved", "target_color"])
        result = sync_sale_inventory_v19(line)
        snapshot_sale_line(line, line.product_size, line.sale_price)
        sync_sale_receivable(line)
    pending = list(line.shortages.filter(resolved=False).select_related("source_color"))
    return render(
        request,
        "core/_sale_saved_final.html",
        {
            "line": line,
            "pending": pending,
            "colors": Color.objects.filter(active=True),
            "result": result,
        },
    )

