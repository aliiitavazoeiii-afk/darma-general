"""GET-only reports; no financial or stock calculation side effects."""
from urllib.parse import urlencode
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Sum, Q
from django.db.models.functions import Coalesce, TruncDate
from django.shortcuts import render
from django.views.decorators.http import require_GET
from django.utils import timezone
from .dateutils import parse_jalali_date, format_jalali
from .models import (TailorDeliveryHistory, BusinessPayment, DigikalaSettlement,
                     ExcelManualRow, WholesaleReceipt, WholesaleCustomer)
from . import business_tools_v62 as v62
from .business_tools_v14 import _tailor_row

def range_dates(params):
    start = parse_jalali_date(params["start"]) if params["start"] else None
    end = parse_jalali_date(params["end"]) if params["end"] else None
    if start and end and start > end:
        raise ValueError("تاریخ شروع نمی‌تواند بعد از پایان باشد.")
    return start, end

def date_filter(qs, start, end, field="date"):
    if start:
        qs = qs.filter(**{field+"__gte": start})
    if end:
        qs = qs.filter(**{field+"__lte": end})
    return qs

@login_required
@require_GET
def tailor_delivery(request):
    params = {k: request.GET.get(k,"").strip() for k in ("tailor","kind","color","start","end","basis")}
    qs = TailorDeliveryHistory.objects.all()
    for k in ("tailor","kind","color"):
        if params[k]:
            qs = qs.filter(**{k:params[k]})
    error = ""
    try:
        start,end = range_dates(params)
        if params["basis"] == "document":
            qs = date_filter(qs,start,end,"business_date")
        else:
            qs = qs.annotate(audit_date=Coalesce(TruncDate("recorded_at"),"business_date"))
            qs = date_filter(qs,start,end,"audit_date")
    except ValueError as exc:
        error = str(exc)
        qs = qs.none()
    page = Paginator(qs,60).get_page(request.GET.get("page"))
    for row in page:
        row.date_j = format_jalali(row.business_date)
        row.time_j = (format_jalali(timezone.localtime(row.recorded_at).date()) + " " +
                      timezone.localtime(row.recorded_at).strftime("%H:%M:%S")) if row.recorded_at else "نامشخص"
        row.event_label = {"delivery":"تحویل","edit":"اصلاح","delete":"حذف / برگشت",
                           "date_edit":"اصلاح تاریخ","legacy":"مانده سند قبلی","legacy_delivery":"تحویل مستند قدیمی"}.get(row.event,row.event)
    return render(request,"core/tailor_delivery_history_v158.html",{
        "page":page,"params":params,"query":urlencode(params),"error":error,
        "tailors":TailorDeliveryHistory.objects.order_by("tailor").values_list("tailor",flat=True).distinct(),
        "colors":TailorDeliveryHistory.objects.order_by("color").values_list("color",flat=True).distinct(),
    })

def _person_options():
    labels = dict(v62.PAYEE_LABELS)
    labels.pop("pedram",None)
    labels["tailor"] = "خیاط / پدرام"
    tailor = _tailor_row(create=False)
    tailor_id = tailor.pk if tailor else None
    labels.update({f"person:{pk}":name for pk,name in ExcelManualRow.objects.filter(section=ExcelManualRow.PERSONS).values_list("pk","title") if pk != tailor_id})
    for key in BusinessPayment.objects.order_by("payee").values_list("payee",flat=True).distinct():
        if key not in ("pedram", f"person:{tailor_id}") and key not in labels:
            labels[key] = v62._payee_label(key)
    labels.update({f"platform:{key}":name for key,name in DigikalaSettlement.SOURCE_CHOICES})
    for pk,name in WholesaleCustomer.objects.filter(account_row__isnull=True,is_pedram=False).values_list("pk","name"):
        labels[f"customer:{pk}"] = name+" (عمده)"
    return labels

@login_required
@require_GET
def person_history(request):
    params = {k:request.GET.get(k,"").strip() for k in ("person","kind","start","end")}
    labels = _person_options()
    person,kind = params["person"],params["kind"]
    tailor = _tailor_row(create=False)
    if tailor and person == f"person:{tailor.pk}":
        person = params["person"] = "tailor"
    p = BusinessPayment.objects.all()
    d = DigikalaSettlement.objects.all()
    w = WholesaleReceipt.objects.all()
    error = ""
    try:
        start,end = range_dates(params)
        if person and person not in labels:
            raise ValueError("شخص یا طرف حساب نامعتبر است.")
        if kind not in ("","payment","receipt"):
            raise ValueError("نوع تراکنش نامعتبر است.")
        p,d,w = [date_filter(qs,start,end) for qs in (p,d,w)]
        if person:
            aliases = ["tailor","pedram"] + ([f"person:{tailor.pk}"] if tailor else [])
            p = p.filter(payee__in=aliases if person=="tailor" else [person])
            d = d.filter(source=person.split(":",1)[1]) if person.startswith("platform:") else d.none()
            if person.startswith("person:"):
                w = w.filter(customer__account_row_id=int(person.split(":",1)[1]),customer__account_row__section=ExcelManualRow.PERSONS,customer__is_pedram=False)
            elif person.startswith("customer:"):
                w = w.filter(customer_id=int(person.split(":",1)[1]))
            elif person == "tailor":
                w = w.filter(Q(customer__is_pedram=True) | Q(customer__account_row_id=tailor.pk)) if tailor else w.filter(customer__is_pedram=True)
            else:
                w = w.none()
        if kind=="payment":
            d,w=d.none(),w.none()
        elif kind=="receipt":
            p=p.none()
    except (ValueError,TypeError) as exc:
        error=str(exc)
        p,d,w=p.none(),d.none(),w.none()
    payment_total=p.aggregate(v=Sum("amount"))["v"] or 0
    receipt_total=(d.aggregate(v=Sum("amount"))["v"] or 0)+(w.aggregate(v=Sum("amount"))["v"] or 0)
    # Collect only lightweight identifiers for global sorting and pagination.
    keys = [(x[1],x[0],"payment") for x in p.values_list("pk","date")]
    keys += [(x[1],x[0],"platform") for x in d.values_list("pk","date")]
    keys += [(x[1],x[0],"wholesale") for x in w.values_list("pk","date")]
    keys.sort(reverse=True)
    page=Paginator(keys,60).get_page(request.GET.get("page"))
    pay={row.pk:row for row in v62._payment_rows(queryset=p.filter(pk__in=[pk for _,pk,t in page if t=="payment"]))}
    platforms={row.pk:row for row in d.filter(pk__in=[pk for _,pk,t in page if t=="platform"])}
    wholesale={row.pk:row for row in w.filter(pk__in=[pk for _,pk,t in page if t=="wholesale"]).select_related("customer","customer__account_row")}
    rows=[]
    for when,pk,typ in page:
        obj=(pay if typ=="payment" else platforms if typ=="platform" else wholesale).get(pk)
        if obj is None:
            continue
        if typ=="payment":
            name=obj.payee_label
            note=obj.display_note
            source=obj.source_account_label
        elif typ=="platform":
            name=labels.get("platform:"+obj.source,obj.source)
            note=obj.note
            source="دریافت پلتفرم"
        else:
            name=obj.customer.name
            note=obj.note
            source="تسویه فروش عمده"
        rows.append({"date":format_jalali(when),"person":name,"amount":obj.amount,
                     "kind":"payment" if typ=="payment" else "receipt","note":note,"source":source,
                     "reference":f"{typ}:{pk}"})
    return render(request,"core/person_payment_history_v158.html",{
        "params":params,"labels":labels.items(),"page":page,"rows":rows,"query":urlencode(params),
        "payment_total":payment_total,"receipt_total":receipt_total,"error":error})
