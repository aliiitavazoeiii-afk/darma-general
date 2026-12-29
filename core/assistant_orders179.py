from collections import Counter, defaultdict
from datetime import datetime
from zoneinfo import ZoneInfo
from .models import SaleLine, ProductSize, StockBalance
from .digikala_zero_guard_v65 import _resolved_identity
from .variant_sale_v12 import is_variable_color_product_code, resolve_variable_product_color
from .supply_v81 import read, save
from .variant_sale_v12 import _color_for_name
from .azar_pack_colors_v152 import effective_sale_compositions
from types import SimpleNamespace
from .forecast179 import timeline

TZ = ZoneInfo("Asia/Tehran")
FILE = 'assistant-orders179.json'

def recipe(row, catalog):
    product, size, title = _resolved_identity(row)
    if not product or product.brand.name != 'دارما' or not size:
        return
    ps = catalog.get((product.pk,size))
    if not ps:
        return
    parts = Counter()
    if is_variable_color_product_code(product.code):
        name = resolve_variable_product_color(product.code,title)
        if not name:
            return
        parts[_color_for_name(name).name,size] = product.pack_qty
    else:
        line = SimpleNamespace(product_size=ps,day=SimpleNamespace(date=datetime.now(TZ).date()))
        for c in effective_sale_compositions(line):
            parts[c.color.name,size] += c.qty
    if not parts or min(parts.values())<=0 or sum(parts.values())!=product.pack_qty:
        return
    return ps, parts

def catalog():
    return {(ps.product_id,ps.size.name):ps for ps in ProductSize.objects.filter(
        active=True,product__active=True,product__brand__name='دارما'
    ).select_related('product','size').prefetch_related('product__composition__color')}

def collect():
    from .digikala_center_v44 import get_daily_orders_center
    board = get_daily_orders_center(force=True)
    if not board.get('verified'):
        raise ValueError('unverified')
    products = catalog()
    orders, skipped = [],0
    for i,group in enumerate(('due_products','tomorrow_products','day_after_products')):
        for p in board[group]:
            for v in p['variants']:
                if 'تکوین' in v['title']:
                    continue
                try:
                    match = recipe({'title':v['title']},products)
                except (ValueError,KeyError):
                    match = None
                if not match:
                    skipped+=v['qty']
                    continue
                ps,parts = match
                orders.append([i,ps.pk,ps.size.name,v['qty'],[[k[0],n] for k,n in parts.items()]])
    return dict(date=board['today_date'],stamp=board['updated_at'],orders=orders,
                skipped=skipped,unknown=board['unknown_total'],later=board['later_total'],
                split=board['date_split_ok'],totals=[board[x+'_total'] for x in ('due','tomorrow','day_after')])

def inputs(today):
    cells = defaultdict(Counter)
    for c,s,l,q in StockBalance.objects.filter(brand__name='دارما').values_list(
            'color__name','size__name','location__key','qty'):
        cells[c,s][l]+=q
    booked = defaultdict(lambda:[0,0,0])
    try:
        snap = read(FILE)
        stamp = datetime.fromisoformat(snap['stamp']).astimezone(TZ)
        age = (datetime.now(TZ)-stamp).total_seconds()
        if snap['date']!=today.isoformat() or not 0<=age<=1800:
            raise ValueError('expired')
    except (OSError,ValueError,KeyError,TypeError):
        return cells,booked,{'ok':False}
    # Reconcile today's already debited packs by product-size; no cross-SKU offsets.
    used = Counter()
    for ps,q in SaleLine.objects.filter(day__date=today,product_size__product__brand__name='دارما').values_list(
            'product_size_id','inventory_applied_quantity'):
        used[ps]+=q
    overlap = 0
    for i,ps,size,qty,parts in snap['orders']:
        if not i:
            taken = min(used[ps],qty)
            used[ps]-=taken
            qty-=taken
            overlap+=taken
        for color,n in parts:
            booked[color,size][i]+=qty*n
    snap.update(ok=True,time=stamp.strftime('%H:%M'),overlap=overlap)
    return cells,booked,snap
