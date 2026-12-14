from datetime import date
from django.test import TestCase
from core.models import Brand, Color, Size, StockLocation, StockBalance, ProductCode, ProductSize, SaleDay, SaleLine, InventoryMovement, AccountEntry
from core.daily_order_views_v60 import apply_delivery_reports_v60
from core.daily_order_import_v23 import apply_delivery_preview
from core.finance import sale_line_metrics, digikala_fee_for_unit
from core.finance_excel_v9 import sync_sale_receivable
from core.variant_sale_v12 import sync_variant_inventory
from core.daily_sale_edit_v160 import display_rows, update
from core.stripe_color_price_v164 import backfill
from core.daily_order_import_v8 import DailyOrderImportError

class StripeColorPriceV164Tests(TestCase):
    def setUp(self):
        self.brand=Brand.objects.create(name="دارما")
        self.size=Size.objects.create(name="M")
        self.home=StockLocation.objects.create(key="home",title="خانه")
        StockLocation.objects.create(key="khorshid",title="خورشید")
        self.product=ProductCode.objects.create(brand=self.brand,code="rahrah-01",pack_qty=1)
        self.ps=ProductSize.objects.create(product=self.product,size=self.size,unit_cost=67000,default_sale_price=162000)
        self.colors={}
        for name in ("راه راه","راه راه مشکی","راه راه قرمز","راه راه طوسی"):
            color=Color.objects.create(name=name)
            self.colors[name]=color
            StockBalance.objects.create(brand=self.brand,size=self.size,color=color,location=self.home,qty=20)
        self.day=SaleDay.objects.create(date=date(2026,12,6))
    def preview(self):
        return {"errors":[],"rows":[{"brand":"دارما","code":"rahrah-01","size":"M","quantity":2,"color":n} for n in self.colors]}
    def test_import_and_reimport(self):
        for i in range(2):
            apply_delivery_preview(self.day,self.preview())
            line=SaleLine.objects.get(day=self.day)
            self.assertEqual(line.quantity,8)
            m=sale_line_metrics(line)
            self.assertEqual(m["gross"],1720000)
            self.assertEqual(m["digikala_fee"],4*digikala_fee_for_unit(180000,self.day.date)+4*digikala_fee_for_unit(250000,self.day.date))
            self.assertEqual({r["colors"][0]["name"]:r["price"] for r in display_rows({"line":line,**m})},{"سرمه‌ای":250000,"مشکی":250000,"قرمز":180000,"طوسی":180000})
            self.assertEqual(list(StockBalance.objects.order_by("pk").values_list("qty",flat=True)),[18]*4)
        update(line.pk,self.colors["راه راه"].pk,1,250000)
        with self.assertRaises(DailyOrderImportError):
            apply_delivery_preview(self.day,self.preview())
    def test_backfill_preview_preserves_stock_and_previous_day(self):
        old=SaleDay.objects.create(date=date(2026,12,5))
        for day in (old,self.day):
            line=SaleLine.objects.create(day=day,product_size=self.ps,quantity=4,sale_price=162000)
            sync_variant_inventory(line,{n:1 for n in self.colors})
            sync_sale_receivable(line)
        line=SaleLine.objects.get(day=self.day)
        before=sale_line_metrics(line)
        count=InventoryMovement.objects.count()
        stock=list(StockBalance.objects.values_list("pk","qty"))
        self.assertEqual(backfill()[0]["after"],860000)
        line.refresh_from_db()
        self.assertEqual(sale_line_metrics(line),before)
        self.assertTrue(backfill(apply=True)[0]["changed"])
        line.refresh_from_db()
        m=sale_line_metrics(line)
        self.assertEqual((m["gross"],m["cogs"]),(860000,before["cogs"]))
        self.assertEqual(AccountEntry.objects.get(reference=f"sale:{line.pk}:digikala").delta,m["gross"]-m["digikala_fee"])
        self.assertEqual(sale_line_metrics(SaleLine.objects.get(day=old))["gross"],648000)
        self.assertEqual(InventoryMovement.objects.count(),count)
        self.assertEqual(list(StockBalance.objects.values_list("pk","qty")),stock)
        self.assertFalse(backfill(apply=True)[0]["changed"])
