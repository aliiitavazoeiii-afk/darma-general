from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.http import require_GET
from urllib.parse import urlencode
from datetime import timedelta
from .dateutils import parse_jalali_date, format_jalali
from .models import InventoryHistoryEvent, Brand, Size, Color

KINDS = {"transfer": "انتقال", "adjust": "اصلاح موجودی", "sale": "فروش", "production": "تحویل / تولید", "purchase": "خرید"}
EVENTS = {"legacy": "سابقه موجود", "insert": "ثبت", "update": "ویرایش", "delete": "حذف / برگشت"}
LOCATIONS = {"home": "خانه", "khorshid": "خورشید"}

@login_required
@require_GET
def history(request):
    params = {k: request.GET.get(k, "").strip() for k in ("source", "kind", "brand", "size", "color", "location", "start", "end")}
    source = "balance" if params["source"] == "balance" else "movement"
    params["source"] = source
    qs = InventoryHistoryEvent.objects.filter(source=source)
    for k in ("brand", "size", "color", "location"):
        if params[k]:
            qs = qs.filter(**{k: params[k]})
    if source == "movement" and params["kind"] in KINDS:
        qs = qs.filter(kind=params["kind"])
    error = ""
    try:
        if params["start"]:
            qs = qs.filter(occurred_at__date__gte=parse_jalali_date(params["start"]))
        if params["end"]:
            qs = qs.filter(occurred_at__date__lte=parse_jalali_date(params["end"]))
    except ValueError as exc:
        error = str(exc)
        qs = qs.none()
    page = Paginator(qs, 60).get_page(request.GET.get("page"))
    for row in page.object_list:
        local = timezone.localtime(row.occurred_at)
        row.display_date = format_jalali(local.date())
        row.display_time = local.strftime("%H:%M:%S")
        row.original_date = format_jalali(timezone.localtime(row.original_at).date()) if row.original_at else ""
        row.kind_label = KINDS.get(row.kind, "تغییر مانده" if row.source == "balance" else row.kind)
        row.event_label = EVENTS.get(row.event, row.event)
        row.location_label = LOCATIONS.get(row.location, row.location)
        row.direction = ""
        if row.kind == "transfer":
            amount = row.new_value if row.new_value is not None else row.old_value
            row.direction = ("خروج از " if amount < 0 else "ورود به ") + row.location_label
        row.effect = (row.new_value or 0) - (row.old_value or 0)
    return render(request, "core/inventory_history_v157.html", {
        "page": page, "params": params, "query": urlencode(params),
        "kinds": KINDS.items(), "locations": LOCATIONS.items(), "error": error,
        "brands": Brand.objects.order_by("name"), "sizes": Size.objects.all(),
        "colors": Color.objects.order_by("name"),
    })
