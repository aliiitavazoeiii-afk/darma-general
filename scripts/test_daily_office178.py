"""Run with python - < scripts/test_daily_office178.py in the web image."""
import os
from datetime import date
from unittest.mock import patch
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
import django
from django.conf import settings
settings.DATABASES = {"default":{"ENGINE":"django.db.backends.sqlite3","NAME":":memory:"}}
django.setup()
from django.db import connection
from core.models import (Brand, Color, Size, ProductCode, ProductComposition, ProductSize,
    StockBalance, StockLocation, SaleDay, SaleLine, SaleAllocation, InventoryMovement, SaleShortage)
from core.final_services import sync_sale_inventory
from core.variant_sale_v12 import sync_variant_inventory
assert connection.settings_dict["NAME"]==":memory:"
with connection.schema_editor() as editor:
    for m in (Brand,Color,Size,ProductCode,ProductComposition,ProductSize,StockLocation,
              StockBalance,SaleDay,SaleLine,SaleAllocation,InventoryMovement,SaleShortage):
        editor.create_model(m)
b=Brand.objects.create(name="دارما")
size=Size.objects.create(name="M")
gray=Color.objects.create(name="طوسی")
white=Color.objects.create(name="سفید")
day=SaleDay.objects.create(date=date(2026,12,29))
for key,qty in [('office',4),('home',20),('khorshid',50)]:
    loc=StockLocation.objects.create(key=key,title=key)
    for c in (gray,white):
        StockBalance.objects.create(brand=b,location=loc,color=c,size=size,qty=qty)
def check(c,n):
    assert dict(StockBalance.objects.filter(color=c).values_list("location__key","qty"))==dict(office=n,home=20,khorshid=50)
for code in ['fixed','s3']:
    p=ProductCode.objects.create(brand=b,code=code,pack_qty=3)
    ProductComposition.objects.create(product=p,color=gray,qty=3)
    ps=ProductSize.objects.create(product=p,size=size)
    line=SaleLine.objects.create(day=day,product_size=ps,quantity=2,sale_price=123)
    def sync():
        if code=='fixed':
            return sync_sale_inventory(line)
        with patch("core.variant_sale_v12._color_for_name",return_value=gray):
            return sync_variant_inventory(line,{gray.name:line.quantity})
    sync()
    check(gray,-2)
    assert line.shortages.get().qty==2
    assert not line.allocations.exclude(location__key='office').exists()
    if code=='fixed':
        line.shortages.update(resolved=True,target_color=white)
        sync()
        check(gray,0)
        check(white,2)
    line.quantity=1
    line.save(update_fields=['quantity'])
    sync()
    check(gray,1)
    check(white,4)
    line.quantity=0
    line.save(update_fields=['quantity'])
    sync()
    check(gray,4)
    check(white,4)
    assert not line.allocations.exists()
assert not InventoryMovement.objects.exclude(location__key='office').exists()
print("V178 SQLITE TEST OK")
