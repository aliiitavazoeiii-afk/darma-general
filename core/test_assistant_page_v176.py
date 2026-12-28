from datetime import datetime, timedelta
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from .assistant_v176 import TZ, build
from .assistant_plan import normal
from .models import (Brand, Color, Size, StockLocation, StockBalance, SaleAllocation, SaleDay,
                     SaleLine, ProductCode, ProductSize, MaterialReportBlock, InventoryMovement)


class AssistantPage(TestCase):
    def test_readonly(self):
        day = datetime.now(TZ).date() - timedelta(days=1)
        while not normal(day):
            day -= timedelta(days=1)
        b = Brand.objects.create(name="دارما")
        pink = Color.objects.create(name="صورتی")
        size = Size.objects.create(name="XL")
        ps = ProductSize.objects.create(product=ProductCode.objects.create(
            code="P5",brand=b,pack_qty=5), size=size)
        line = SaleLine.objects.create(day=SaleDay.objects.create(date=day), product_size=ps,quantity=2)
        for k in ("home","office","khorshid"):
            loc = StockLocation.objects.create(key=k,title=k)
            StockBalance.objects.create(brand=b,location=loc,color=pink,size=size,qty=1)
        SaleAllocation.objects.create(sale_line=line,location=loc,color=pink,qty=2)
        MaterialReportBlock.objects.create(brand=b,date=day,input_data={"pink":{"cut":"40","fabric_code":"P9"}},
                                           output_data={"pink":{"xl":10}})
        url=reverse("assistant_v176")
        self.assertEqual(self.client.get(url).status_code,302)
        self.client.force_login(get_user_model().objects.create_user(username="check_assistant"))
        page=self.client.get(url)
        self.assertContains(page,"P9")
        self.assertContains(page,"پس‌فردا")
        self.assertNotContains(page,"اتاق کنترل")
        row=page.context["risks"][0]
        self.assertEqual(row["items"][0]["qty"],3)
        self.assertEqual(row["left"],30)
        self.assertEqual(StockBalance.objects.filter(qty=1).count(),3)
        self.assertEqual(InventoryMovement.objects.count(),0)
