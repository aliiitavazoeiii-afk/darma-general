from .audit169 import audit
from .packing166 import packing
from .reconcile167 import norm, match, SIZES
from datetime import datetime, timedelta
from collections import Counter

from django.contrib.auth.decorators import user_passes_test
from django.db.models import Sum
from django.shortcuts import render, redirect
from django.conf import settings
from django.core.cache import cache
import subprocess
import sys
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from .models import ProductSize, SaleLine, StockBalance
from .supply_v81 import allocate, read, save


@user_passes_test(lambda user: user.is_active and user.is_staff)
@require_http_methods(['GET', 'POST'])
def supply(request):
    if request.method == 'POST' and 'sync' in request.POST:
        if cache.add('supply81-start', True, 45):
            subprocess.Popen([sys.executable, str(settings.BASE_DIR / 'manage.py'), 'supply81'],
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
        return redirect(request.path + '?sync=1')
    snap = read('latest.json')
    rows = snap.get('rows', [])
    rows.sort(key=lambda r: (-(r['due'] or 0), -(r['total'] or 0), r['pk']))
    today = timezone.localdate()
    sales = SaleLine.objects.filter(day__date__gte=today-timedelta(days=28), day__date__lt=today,
                                    product_size__product__brand__name='دارما', quantity__gt=0)
    sold = dict(sales.values_list('product_size_id').annotate(n=Sum('quantity')))
    days = sales.values('day__date').distinct().count()
    previous = SaleLine.objects.filter(day__date__gte=today-timedelta(days=56),
        day__date__lt=today-timedelta(days=28), product_size__product__brand__name='دارما',quantity__gt=0)
    prior = dict(previous.values_list('product_size_id').annotate(n=Sum('quantity')))
    prior_days = previous.values('day__date').distinct().count()
    mode = request.POST.get('forecast','half')
    if mode not in ('half','prior','raw'):
        mode = 'half'
    stock = StockBalance.objects.filter(brand__name='دارما', location__key='khorshid')
    physical = {(s, c): q for s, c, q in stock.values_list('size__name','color__name','qty')}
    balances = {key:max(0,n) for key,n in physical.items()}
    home = {(s,c):q for s,c,q in StockBalance.objects.filter(brand__name='دارما',location__key='home').values_list('size__name','color__name','qty')}
    items = ProductSize.objects.filter(active=True, product__active=True, product__brand__name='دارما')
    products = {}
    catalog = {}
    white = request.POST.get('white') == 'on'
    for x in items.select_related('product','size').prefetch_related('product__composition__color'):
        code, size = x.product.code, x.size.name
        recipe = Counter()
        changed = False
        for line in x.product.composition.all():
            color = line.color.name
            if white and code == '400' and size in ('M','XL','XXL','2XL') and color in ('طوسی','توسی'):
                color, changed = 'سفید', True
            recipe[size, color] += line.qty
        valid = bool(recipe) and min(recipe.values()) > 0 and sum(recipe.values()) == x.product.pack_qty
        label = f'{code} / {size}'
        catalog.setdefault((norm(code),SIZES.get(size,size),x.product.pack_qty),[]).append(label)
        raw = sold.get(x.pk,0)
        old = prior.get(x.pk,0)
        estimate = {'half':raw/2,'prior':old,'raw':raw}[mode]
        products[label] = dict(code=code, size=size, label=label, sold=estimate, raw=raw, prior=old,
                               recipe=recipe if valid else {}, changed=changed,
                               free=0, open=0, hold=True, ids=[], plan=None)
    mapping = read('mapping.json')
    issues = []
    preview = request.method == 'POST'
    same = preview and request.POST.get('at') == snap.get('at')
    if same:
        for k, v in request.POST.items():
            if k.startswith('dk_') and k[3:].isdigit():
                if v not in products and v != 'سایر':
                    v = ''
                mapping[k[3:]] = v
        save('mapping.json', mapping)
    if preview and not same:
        issues.append('گزارش تغییر کرد. صفحه را دوباره بررسی کنید.')
    missing = 0
    for row in rows:
        key = str(row['pk'])
        label = mapping.get(key) or match(row['title'], catalog)
        row['label'] = label
        if row['total'] is None or row['free'] is None:
            continue
        if label == 'سایر':
            continue
        if label not in products:
            if row["total"] or row["free"]:
                missing += 1
            continue
        p = products[label]
        p['ids'].append(key)
        p['hold'] = False
        p['open'] += row['total'] or 0
        p['free'] += row['free'] or 0
    if missing:
        issues.append(f'{missing} تنوع دارای تعهد یا موجودی آزاد هنوز به کد داخلی وصل نشده است.')
    if not snap.get('ready') or snap.get('status',{}).get('in_transit'):
        issues.append('اطلاعات ناقص، تعهد ناسازگار یا کالا در راه است. تأمین خودکار متوقف شد.')
    if snap and (timezone.now()-datetime.fromisoformat(snap['at']) > timedelta(hours=2)
                 or datetime.fromisoformat(snap['at']).date() != today):
        issues.append('گزارش قدیمی است. همگام‌سازی لازم است.')
    if mode == 'prior' and prior_days < 14:
        issues.append('سابقه دوره قبل برای محاسبه کافی نیست.')
    if days < 14:
        issues.append('کمتر از ۱۴ روز سابقه فروش در ۲۸ روز اخیر ثبت شده است.')
    if any(p['open'] and not p['recipe'] for p in products.values()):
        issues.append('ترکیب یک پک دارای سفارش ناقص است.')
    if not request.POST.get('first'):
        issues.append('پیش‌نمایش فقط برای محموله اول و قبل از بسته‌بندی است.')
    capacity = 400 if request.POST.get('cap') == '400' else 300
    gap = int(request.POST.get('gap')) if request.POST.get('gap') in ('1','2','3') else 3
    ranked = sorted(products.values(), key=lambda p: -p['sold'])
    deficits = {}
    if not issues:
        deficits = allocate(ranked, balances, capacity - sum(r['total'] for r in rows if r['label'] == 'سایر'), gap)
    totals28 = Counter()
    for p in ranked:
        totals28[p['code']] += p['raw']
    context = dict(mode=mode, prior_days=prior_days,top28=totals28.most_common(5), unresolved=[r for r in rows if r['total'] and r['tomorrow'] is None],sync=request.GET.get('sync'), snap=snap, rows=rows, products=ranked, days=days, issues=issues,
                   deficits=deficits, cap=capacity, gap=gap, white=white, probe=read('probe.json'),
                   proposed=sum(p['plan'] or 0 for p in ranked),
                   overload=max(0, (snap.get('status') or {}).get('open_packs',0)-capacity))
    context["picks"], context["totals"] = packing(rows)
    context['audit'] = audit(rows,products,physical,home)
    context['tom_audit'] = audit([dict(r,total=r['tomorrow']) for r in rows],products,physical,home)
    if len(rows) > 950:
        for r in rows:
            r['editable'] = bool(r['total'] or r['free'] or r['label'])
        if sum(r['editable'] for r in rows)>950:
            issues.append('تعداد ردیف‌ها بیشتر از ظرفیت فرم است.')
            for r in rows:
                r['editable'] = bool(r['total'] or r['free'])
    else:
        for r in rows:
            r['editable'] = True
    return render(request, 'core/supply81.html', context)
