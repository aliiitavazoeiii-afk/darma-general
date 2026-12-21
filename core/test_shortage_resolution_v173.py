from datetime import date
from types import SimpleNamespace
from unittest.mock import patch

from django.http import HttpResponse
from django.test import TestCase, RequestFactory

from .daily_color_swap_v172 import _fingerprint, swap
from .excel_sales import shortage_resolve
from .final_services import resolve_shortage, sync_sale_inventory
from .sale_inventory_v19 import sync_sale_inventory_v19
from .finance import sale_line_metrics
from .models import (Account, AccountEntry, Brand, Color, InventoryMovement, ProductCode,
                     ProductComposition, ProductSize, SaleAllocation, SaleDay, SaleLine,
                     SaleShortage, SaleSnapshot, Size, StockBalance, StockLocation)


class ColorSwapShortageTests(TestCase):
    def setUp(self):
        self.brand = Brand.objects.create(name="دارما")
        self.size = Size.objects.create(name="M")
        self.home = StockLocation.objects.create(key="home", title="خانه")
        self.sun = StockLocation.objects.create(key="khorshid", title="خورشید")
        self.gray, self.white, self.pink, self.red, self.navy = [
            Color.objects.create(name=n) for n in ("طوسی","سفید","صورتی","قرمز","سرمه ای")]
        for color in (self.gray,self.white,self.pink,self.red,self.navy):
            for loc in (self.home,self.sun):
                StockBalance.objects.create(brand=self.brand,size=self.size,color=color,
                                            location=loc,qty=10)
        self.set_balance(self.pink,0)
        self.day=SaleDay.objects.create(date=date(2026,12,20))
        self.line=self.create_line(self.brand,"FIXED-3")
        account=Account.objects.create(key=Account.DIGIKALA,title="دیجی‌کالا")
        self.entry=AccountEntry.objects.create(account=account,date=self.day.date,delta=12345,
                     title="مبلغ تاریخی",reference=f"sale:{self.line.pk}:digikala",entry_type="sale")

    def create_line(self,brand,code):
        product=ProductCode.objects.create(brand=brand,code=code,pack_qty=3)
        for color in (self.gray,self.white,self.pink):
            ProductComposition.objects.create(product=product,color=color,qty=1)
        ps=ProductSize.objects.create(product=product,size=self.size,unit_cost=100)
        line=SaleLine.objects.create(day=self.day,product_size=ps,quantity=3,sale_price=5000)
        SaleSnapshot.objects.create(sale_line=line,pack_qty=3,unit_cost=100,digikala_fee_unit=200)
        sync_sale_inventory_v19(line)
        line.refresh_from_db()
        return line

    def balance(self,color,loc=None):
        return StockBalance.objects.get(brand=self.brand,size=self.size,color=color,
                                        location=loc or self.home).qty

    def set_balance(self,color,qty):
        StockBalance.objects.filter(brand=self.brand,size=self.size,color=color,location=self.home).update(qty=qty)

    def amounts(self,line):
        result={}
        for a in line.allocations.all(): result[a.color_id]=result.get(a.color_id,0)+a.qty
        return result

    def swap_gray(self,line):
        line.refresh_from_db()
        assert swap(line.pk,self.gray.pk,self.white.pk,_fingerprint(line,list(line.allocations.all())))==3
        line.refresh_from_db()

    def assert_correct(self,line,before,entry=None):
        line.refresh_from_db()
        self.assertEqual(self.amounts(line),{self.white.pk:6,self.red.pk:3})
        self.assertEqual((self.balance(self.gray),self.balance(self.white),self.balance(self.pink),self.balance(self.red)),(10,4,0,7))
        self.assertEqual(self.balance(self.gray,self.sun),10)
        self.assertEqual(self.balance(self.white,self.sun),10)
        self.assertEqual(sale_line_metrics(line),before)
        self.assertEqual(line.inventory_applied_quantity,3)
        if entry:
            self.assertEqual(AccountEntry.objects.get(pk=entry.pk).delta,12345)
        self.assertEqual(InventoryMovement.objects.filter(reference=f"sale:{line.pk}:recalc").count(),0)

    def test_service_preserves_swapped_color_and_money(self):
        before=sale_line_metrics(self.line)
        self.swap_gray(self.line)
        self.assertEqual(self.balance(self.gray),10)
        self.assertEqual(self.balance(self.white),4)
        shortage=self.line.shortages.get(source_color=self.pink,resolved=False)
        resolve_shortage(shortage,target_color=self.red)
        self.assert_correct(self.line,before,self.entry)
        shortage.refresh_from_db()
        self.assertTrue(shortage.resolved)
        self.assertEqual(shortage.target_color,self.red)
        count=InventoryMovement.objects.count()
        with self.assertRaises(ValueError):
            resolve_shortage(shortage,target_color=self.navy)
        self.assertEqual(InventoryMovement.objects.count(),count)

    def test_active_http_route_no_snapshot_or_ledger_rewrite(self):
        before=sale_line_metrics(self.line)
        self.swap_gray(self.line)
        shortage=self.line.shortages.get(source_color=self.pink,resolved=False)
        request=RequestFactory().post("/",{"target_color":self.red.pk})
        request.user=SimpleNamespace(is_authenticated=True)
        with patch("core.excel_sales.render",return_value=HttpResponse("ok")):
            response=shortage_resolve(request,shortage.pk)
        self.assertEqual(response.status_code,200)
        self.assert_correct(self.line,before,self.entry)

    def test_recalc_rejected_and_delete_returns_correct_colors(self):
        self.swap_gray(self.line)
        old=self.amounts(self.line)
        count=InventoryMovement.objects.count()
        with self.assertRaises(ValueError): sync_sale_inventory(self.line)
        with self.assertRaises(ValueError): sync_sale_inventory_v19(self.line)
        self.assertEqual(self.amounts(self.line),old)
        self.assertEqual(InventoryMovement.objects.count(),count)
        self.line.quantity=0
        self.line.save(update_fields=["quantity"])
        sync_sale_inventory_v19(self.line)
        self.assertEqual((self.balance(self.gray),self.balance(self.white),self.balance(self.pink)),(10,10,0))
        self.assertFalse(self.line.allocations.exists())

    def test_keep_negative_and_insufficient_target(self):
        self.swap_gray(self.line)
        short=self.line.shortages.get(source_color=self.pink,resolved=False)
        self.set_balance(self.red,1)
        resolve_shortage(short,target_color=self.red)
        extra=self.line.shortages.get(source_color=self.red,resolved=False)
        self.assertEqual(extra.qty,2)
        self.assertEqual(self.balance(self.red),-2)
        count=InventoryMovement.objects.count()
        resolve_shortage(extra,keep_negative=True)
        self.assertEqual(InventoryMovement.objects.count(),count)
        self.assertEqual(self.balance(self.red),-2)
        self.assertEqual(self.amounts(self.line),{self.white.pk:6,self.red.pk:3})

    def test_failed_validation_rolls_back(self):
        self.swap_gray(self.line)
        s=self.line.shortages.get(source_color=self.pink,resolved=False)
        count=InventoryMovement.objects.count()
        for target in (None,self.pink):
            with self.assertRaises(ValueError): resolve_shortage(s,target_color=target)
        self.assertEqual(InventoryMovement.objects.count(),count)
        s.refresh_from_db();self.assertFalse(s.resolved)
        self.assertEqual(self.amounts(self.line),{self.white.pk:6,self.pink.pk:3})

    def test_anbaresh_uses_darma_stock(self):
        # undo fixture to isolate balances
        self.line.quantity=0
        self.line.save(update_fields=["quantity"])
        sync_sale_inventory_v19(self.line)
        channel=Brand.objects.create(name="انبارش")
        line=self.create_line(channel,"FIXED-3")
        before=sale_line_metrics(line)
        self.swap_gray(line)
        resolve_shortage(line.shortages.get(source_color=self.pink,resolved=False),target_color=self.red)
        self.assert_correct(line,before)
        self.assertFalse(StockBalance.objects.filter(brand=channel).exists())
        self.assertFalse(InventoryMovement.objects.filter(reference=f"anbaresh-sale:{line.pk}:recalc").exists())
