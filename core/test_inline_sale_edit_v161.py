from core.test_daily_sale_edit_v160 import DailySaleEditV160Tests
from core.models import InventoryMovement, AccountEntry, SaleLine
from core.daily_sale_edit_v160 import update,display_rows,_signature
from core.finance import sale_line_metrics,base_sale_line_metrics
from core.finance_excel_v9 import sync_sale_receivable
from core.variant_sale_v12 import sync_variant_inventory
from core.final_services import sync_sale_inventory
from django.urls import reverse

class InlineSaleEditV161Tests(DailySaleEditV160Tests):
    def test_manual_color_values_and_receivable(self):
        line=self.line("s3",1,6,150000)
        sync_variant_inventory(line,{n:2 for n in self.colors})
        line.refresh_from_db()
        baseline=sale_line_metrics(line)
        prior=InventoryMovement.objects.count()
        update(line.pk,self.colors["سفید"].pk,2,150000,
               manual={"gross":"320000","digikala_fee":"80000","cogs":"120000","profit":"99999","margin":"28.5"})
        line.refresh_from_db()
        rows={r["colors"][0]["name"]:r for r in display_rows({"line":line,**sale_line_metrics(line)})}
        self.assertEqual(rows["سفید"]["gross"],320000)
        self.assertEqual(rows["سفید"]["profit"],99999)
        self.assertEqual(rows["سفید"]["margin"],28.5)
        self.assertTrue(rows["سفید"]["manual_conflict"])
        self.assertEqual(rows["مشکی"]["gross"],300000)
        self.assertFalse(rows["مشکی"]["manual"])
        m=sale_line_metrics(line)
        self.assertEqual(m["gross"],920000)
        self.assertEqual(m["profit"],sum(r["profit"] for r in rows.values()))
        self.assertEqual(m["digikala_fee"],sum(r["digikala_fee"] for r in rows.values()))
        self.assertEqual(line.gross_sales,m["gross"])
        self.assertEqual(AccountEntry.objects.get(reference=f"sale:{line.pk}:digikala").delta,m["gross"]-m["digikala_fee"])
        self.assertEqual(InventoryMovement.objects.count(),prior)
        self.assertEqual(line.snapshot.unit_cost,67000)
        update(line.pk,self.colors["سفید"].pk,2,150000,reset_manual=True)
        line.refresh_from_db()
        self.assertEqual(sale_line_metrics(line),baseline)

    def test_fixed_manual_then_quantity_resets_old_totals(self):
        line=self.line("400",4,5,600000)
        from core.models import ProductComposition
        ProductComposition.objects.create(product=line.product_size.product,color=self.colors["سفید"],qty=4)
        sync_sale_inventory(line);line.refresh_from_db()
        update(line.pk,0,5,600000,manual={"gross":2900000,"digikala_fee":600000,"cogs":1000000})
        line.refresh_from_db()
        self.assertEqual(sale_line_metrics(line)["profit"],1300000)
        self.assertEqual(line.snapshot.unit_cost,67000)
        update(line.pk,0,4,600000,manual={"digikala_fee":400000})
        line.refresh_from_db()
        m=sale_line_metrics(line)
        self.assertEqual((m["gross"],m["digikala_fee"],m["cogs"]),(2400000,400000,1072000))
        self.assertEqual(self.stock("سفید"),84)
        self.assertEqual(line.report_edit_data["manual"],{"0":{"digikala_fee":400000}})
        update(line.pk,0,0,600000)
        line.refresh_from_db()
        self.assertEqual(sale_line_metrics(line)["gross"],0)
        self.assertNotIn("manual",line.report_edit_data)
        self.assertFalse(AccountEntry.objects.filter(reference=f"sale:{line.pk}:digikala").exists())
        self.assertEqual(self.stock("سفید"),100)

    def test_inline_get_post_and_invalid_rolls_back(self):
        line=self.line("s3",1,6,150000)
        sync_variant_inventory(line,{n:2 for n in self.colors})
        line.refresh_from_db()
        url=reverse("daily_sale_edit_v160",args=[line.pk,self.colors["سفید"].pk])
        headers={"HTTP_X_REQUESTED_WITH":"XMLHttpRequest"}
        resp=self.client.get(url,**headers);self.assertEqual(resp.status_code,200)
        token=resp.json()["token"]
        fields={"token":token,"quantity":1,"sale_price":150000,"reviewed":"yes","manual_margin":"nan"}
        resp=self.client.post(url,fields,**headers)
        self.assertEqual(resp.status_code,400)
        self.assertEqual(self.stock("سفید"),98)
        fields["manual_margin"]="10.5"
        fields["manual_gross"]="145000"
        resp=self.client.post(url,fields,**headers)
        self.assertEqual(resp.status_code,200)
        self.assertEqual(self.stock("سفید"),99)
        self.assertEqual(self.stock("مشکی"),98)
        self.assertEqual(self.client.post(url,fields,**headers).status_code,400)
        page=self.client.get(reverse("daily_report",args=[self.day.pk]))
        self.assertContains(page,'data-inline-action="edit"')
        self.assertContains(page,'data-field="gross"')
        self.assertContains(page,"دستی")

    def test_profit_negative_and_manual_clear_one_field(self):
        line=self.line("s3",1,6,150000)
        sync_variant_inventory(line,{n:2 for n in self.colors})
        line.refresh_from_db()
        key=self.colors["سفید"].pk
        update(line.pk,key,2,150000,manual={"profit":-12000,"margin":-4,"digikala_fee":123000})
        line.refresh_from_db()
        update(line.pk,key,2,150000,manual={"profit":None,"margin":None})
        line.refresh_from_db()
        self.assertEqual(line.report_edit_data["manual"][str(key)],{"digikala_fee":123000})
        rows={r["colors"][0]["name"]:r for r in display_rows({"line":line,**sale_line_metrics(line)})}
        self.assertEqual(rows["سفید"]["profit"],43000)
