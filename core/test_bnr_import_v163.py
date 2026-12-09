from datetime import date
from django.test import TestCase
from core.models import Brand, Color, ProductCode, ProductComposition, ProductSize, Size, SaleDay, SaleLine, StockBalance, StockLocation, InventoryMovement
from core.daily_order_import_v23 import preview_delivery_report
from core.daily_order_views_v60 import apply_delivery_reports_v60
from core.daily_order_import_v8 import DailyOrderImportError
from core.title_product_resolver_v27 import resolve_product_from_title
from core.test_digikala_title_v149 import single_row_xlsx

TITLE = "شورت زنانه دارما مدل BNR مجموعه 3 عددی | 36-38 | قرمز | گارانتی اصالت و سلامت فیزیکی کالا"

class BNRImportV163Tests(TestCase):
    def setUp(self):
        self.brand=Brand.objects.create(name="دارما")
        self.size=Size.objects.create(name="M")
        self.home=StockLocation.objects.create(key="home",title="خانه")
        StockLocation.objects.create(key="khorshid",title="خورشید")
        self.red=Color.objects.create(name="قرمز")
        self.black=Color.objects.create(name="مشکی")
        self.product=ProductCode.objects.create(brand=self.brand,code="bnr",title="BNR",pack_qty=3,active=True)
        self.ps=ProductSize.objects.create(product=self.product,size=self.size,default_sale_price=750000,active=True)
        # Example fixture only: honor the actual user-configured composition,
        # not the color text in the title or the letters of the product code.
        ProductComposition.objects.create(product=self.product,color=self.red,qty=2)
        ProductComposition.objects.create(product=self.product,color=self.black,qty=1)
        self.stock=StockBalance.objects.create(brand=self.brand,color=self.red,size=self.size,location=self.home,qty=20)
        self.stock2=StockBalance.objects.create(brand=self.brand,color=self.black,size=self.size,location=self.home,qty=20)
        self.day=SaleDay.objects.create(date=date(2026,12,9))
        # Match the uploaded report's positive delivery status.
        self.content=single_row_xlsx(TITLE,seller_code="bnr",quantity=1)

    def test_exact_bnr_title_preview_and_stock(self):
        self.assertEqual(resolve_product_from_title(TITLE).pk,self.product.pk)
        p=preview_delivery_report(self.content,"bnr.xlsx")
        self.assertEqual(p["errors"],[])
        self.assertEqual(p["rows"],[{"brand":"دارما","code":"bnr","size":"M","quantity":1,"color":""}])
        self.assertFalse(SaleLine.objects.exists())
        for _ in range(2):
            apply_delivery_reports_v60(self.day,[(self.content,"bnr.xlsx")])
            self.stock.refresh_from_db()
            self.stock2.refresh_from_db()
            self.assertEqual((self.stock.qty,self.stock2.qty),(18,19))
            line=SaleLine.objects.get(day=self.day,product_size=self.ps)
            self.assertEqual((line.quantity,line.sale_price),(1,750000))
            self.assertEqual(sum(line.allocations.values_list("qty",flat=True)),3)

    def test_bnr_without_active_product_or_size_fails_closed(self):
        self.product.active=False
        self.product.save(update_fields=["active"])
        self.assertTrue(preview_delivery_report(self.content)["errors"])
        self.product.active=True
        self.product.save(update_fields=["active"])
        self.ps.active=False
        self.ps.save(update_fields=["active"])
        self.assertTrue(preview_delivery_report(self.content)["errors"])
        with self.assertRaises(DailyOrderImportError):
            apply_delivery_reports_v60(self.day,[(self.content,"bnr.xlsx")])
        self.assertFalse(SaleLine.objects.exists())
        self.assertFalse(InventoryMovement.objects.exists())

    def test_other_blocked_codes_remain_blocked(self):
        for code in ("KID-220","BLK-01","1111","s1","mass-12"):
            ProductCode.objects.create(brand=self.brand,code=code,pack_qty=3,active=True)
            self.assertIsNone(resolve_product_from_title(TITLE.replace("BNR",code)))
        self.assertIsNone(resolve_product_from_title(TITLE.replace("BNR","BNR-unknown")))
        self.assertIsNone(resolve_product_from_title(TITLE.replace("دارما","تکوین")))

    def test_no_price_does_not_import(self):
        self.ps.default_sale_price=0
        self.ps.save(update_fields=["default_sale_price"])
        with self.assertRaises(DailyOrderImportError):
            apply_delivery_reports_v60(self.day,[(self.content,"bnr.xlsx")])
        self.assertFalse(SaleLine.objects.exists())
        self.assertFalse(InventoryMovement.objects.exists())
