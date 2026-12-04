from datetime import date
from django.test import TestCase
from django.contrib.auth import get_user_model
from django.urls import reverse
from django.core import signing
from core.models import (Brand,Size,Color,StockLocation,StockBalance,ProductCode,
    ProductSize,ProductComposition,SaleDay,SaleLine,SaleSnapshot,InventoryMovement,
    Account,AccountEntry,SaleAllocation)
from core.finance import sale_line_metrics,digikala_fee_for_unit
from core.finance_excel_v9 import sync_sale_receivable
from core.variant_sale_v12 import sync_variant_inventory
from core.final_services import sync_sale_inventory
from core.daily_sale_edit_v160 import update,display_rows,_signature,SALT
from core.daily_order_import_v23 import apply_delivery_preview
from core.daily_order_import_v8 import DailyOrderImportError

class DailySaleEditV160Tests(TestCase):
    def setUp(self):
        self.brand=Brand.objects.create(name="دارما")
        self.size=Size.objects.create(name="XXL")
        self.home=StockLocation.objects.create(key="home",title="خانه")
        self.kh=StockLocation.objects.create(key="khorshid",title="خورشید")
        self.day=SaleDay.objects.create(date=date(2026,12,3))
        self.colors={n:Color.objects.create(name=n) for n in ("سفید","مشکی","کرم")}
        for color in self.colors.values():
            for loc in (self.home,self.kh):
                StockBalance.objects.create(brand=self.brand,size=self.size,color=color,location=loc,qty=100)
        self.account=Account.objects.create(key=Account.DIGIKALA,title="دیجی")
        self.user=get_user_model().objects.create_user(username="daily160")
        self.client.force_login(self.user)

    def line(self,code,pack,qty,price):
        p=ProductCode.objects.create(brand=self.brand,code=code,pack_qty=pack)
        ps=ProductSize.objects.create(product=p,size=self.size,unit_cost=67000,default_sale_price=price)
        line=SaleLine.objects.create(day=self.day,product_size=ps,quantity=qty,sale_price=price)
        SaleSnapshot.objects.create(sale_line=line,pack_qty=pack,unit_cost=67000,
                digikala_fee_unit=digikala_fee_for_unit(price,self.day.date,product_code=code,brand_name="دارما",pack_qty=pack))
        return line

    def stock(self,name,loc=None):
        return StockBalance.objects.get(brand=self.brand,size=self.size,color=self.colors[name],
                                        location=loc or self.home).qty

    def test_exact_color_delete_and_different_prices(self):
        line=self.line("s3",1,6,150000)
        sync_variant_inventory(line,{n:2 for n in self.colors})
        line.refresh_from_db()
        sync_sale_receivable(line)
        prior=InventoryMovement.objects.count()
        update(line.pk,self.colors["سفید"].pk,0,150000)
        line.refresh_from_db()
        self.assertEqual((self.stock("سفید"),self.stock("مشکی"),self.stock("کرم")),(100,98,98))
        self.assertEqual(InventoryMovement.objects.count(),prior+1)
        update(line.pk,self.colors["مشکی"].pk,2,170000)
        line.refresh_from_db()
        self.assertEqual(InventoryMovement.objects.count(),prior+1)
        m=sale_line_metrics(line)
        self.assertEqual((line.quantity,line.inventory_applied_quantity,m["gross"],m["cogs"]),(4,4,640000,268000))
        rows=display_rows({"line":line,**m})
        self.assertEqual({row["colors"][0]["name"]:row["price"] for row in rows},{"مشکی":170000,"کرم":150000})
        self.assertEqual(sum(r["digikala_fee"] for r in rows),m["digikala_fee"])
        self.assertEqual(AccountEntry.objects.get(reference=f"sale:{line.pk}:digikala").delta,m["gross"]-m["digikala_fee"])
        self.assertEqual(line.gross_sales,m["gross"])
        self.assertEqual(self.stock("سفید",self.kh),100)
        with self.assertRaises(DailyOrderImportError):
            apply_delivery_preview(self.day,{"errors":[],"rows":[]})
        update(line.pk,self.colors["کرم"].pk,0,150000)
        update(line.pk,self.colors["مشکی"].pk,0,170000)
        line.refresh_from_db()
        self.assertEqual(line.quantity,0)
        self.assertFalse(line.allocations.exists())
        self.assertFalse(AccountEntry.objects.filter(reference=f"sale:{line.pk}:digikala").exists())
        self.assertEqual(self.stock("کرم"),100)
        self.assertEqual(self.stock("مشکی"),100)

    def test_fixed_pack_reduce_exact_and_cost_preserved(self):
        line=self.line("400",4,5,600000)
        for n,q in (("سفید",2),("مشکی",1),("کرم",1)):
            ProductComposition.objects.create(product=line.product_size.product,color=self.colors[n],qty=q)
        sync_sale_inventory(line)
        line.refresh_from_db()
        sync_sale_receivable(line)
        # Later catalog edits must not recalculate previously shipped colors.
        ProductComposition.objects.filter(product=line.product_size.product,color=self.colors["سفید"]).update(qty=1)
        update(line.pk,0,3,650000)
        line.refresh_from_db()
        self.assertEqual((self.stock("سفید"),self.stock("مشکی"),self.stock("کرم")),(94,97,97))
        self.assertEqual(line.snapshot.unit_cost,67000)
        self.assertEqual(line.snapshot.pack_qty,4)
        self.assertEqual(sale_line_metrics(line)["cogs"],804000)
        self.assertEqual(sale_line_metrics(line)["gross"],1950000)
        update(line.pk,0,4,650000)
        line.refresh_from_db()
        self.assertEqual((self.stock("سفید"),self.stock("مشکی"),self.stock("کرم")),(92,96,96))

    def test_unsafe_partial_and_stale_preview(self):
        line=self.line("400",4,2,600000)
        ProductComposition.objects.create(product=line.product_size.product,color=self.colors["سفید"],qty=4)
        sync_sale_inventory(line)
        line.refresh_from_db()
        state=_signature(line)
        update(line.pk,0,2,610000,state)
        with self.assertRaises(ValueError):
            update(line.pk,0,1,610000,state)
        line.refresh_from_db()
        self.assertEqual(self.stock("سفید"),92)
        line.allocations.all().update(is_replacement=True)
        with self.assertRaises(ValueError):
            update(line.pk,0,1,610000)
        self.assertEqual(self.stock("سفید"),92)

    def test_report_and_form_only_save_on_confirmation(self):
        line=self.line("s3",1,6,150000)
        sync_variant_inventory(line,{n:2 for n in self.colors})
        line.refresh_from_db()
        response=self.client.get(reverse("daily_report",args=[self.day.pk]))
        self.assertEqual(response.status_code,200)
        self.assertEqual(len(response.context["primary_detail_rows"]),3)
        url=reverse("daily_sale_edit_v160",args=[line.pk,self.colors["سفید"].pk])
        response=self.client.get(url)
        self.assertEqual(response.status_code,200)
        self.assertEqual(self.stock("سفید"),98)
        token=response.context["token"]
        self.client.post(url,{"token":token,"quantity":0,"sale_price":150000})
        self.assertEqual(self.stock("سفید"),98)
        self.client.post(url,{"token":token,"quantity":0,"sale_price":150000,"reviewed":"yes"})
        self.assertEqual(self.stock("سفید"),100)
        self.assertEqual(self.stock("مشکی"),98)

    def test_stripe_fee_preserves_date_rule_and_color_labels(self):
        self.day.date=date(2026,11,26)
        self.day.save(update_fields=["date"])
        stripe=Color.objects.create(name="راه راه")
        stripe_black=Color.objects.create(name="راه راه مشکی")
        for color in (stripe,stripe_black):
            StockBalance.objects.create(brand=self.brand,size=self.size,color=color,location=self.home,qty=100)
        line=self.line("rahrah-01",1,4,162500)
        sync_variant_inventory(line,{"راه راه":2,"راه راه مشکی":2})
        update(line.pk,stripe_black.pk,2,170000)
        line.refresh_from_db()
        m=sale_line_metrics(line)
        self.assertEqual(m["digikala_fee"],2*digikala_fee_for_unit(162500,self.day.date,product_code="rahrah-01",brand_name="دارما",pack_qty=1)+2*digikala_fee_for_unit(170000,self.day.date,product_code="rahrah-01",brand_name="دارما",pack_qty=1))
        self.assertEqual({row["colors"][0]["name"] for row in display_rows({"line":line,**m})},{"سرمه‌ای","مشکی"})
        update(line.pk,stripe.pk,0,162500)
        self.assertEqual(StockBalance.objects.get(brand=self.brand,size=self.size,color=stripe,location=self.home).qty,100)
        self.assertEqual(StockBalance.objects.get(brand=self.brand,size=self.size,color=stripe_black,location=self.home).qty,98)

    def test_variable_ten_pack_uses_packages_not_pieces(self):
        line=self.line("mass-06",10,3,1500000)
        sync_variant_inventory(line,{"سفید":2,"مشکی":1})
        update(line.pk,self.colors["سفید"].pk,1,1500000)
        line.refresh_from_db()
        self.assertEqual((self.stock("سفید"),self.stock("مشکی")),(90,90))
        self.assertEqual((line.quantity,sale_line_metrics(line)["shorts"]),(2,20))
