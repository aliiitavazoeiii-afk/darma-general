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


    def test_inline_script_rendered_in_body(self):
        from html.parser import HTMLParser
        line=self.line("s3",1,6,150000)
        sync_variant_inventory(line,{n:2 for n in self.colors})
        response=self.client.get(reverse("daily_report",args=[self.day.pk]))
        class LocationParser(HTMLParser):
            def __init__(self):
                super().__init__()
                self.in_title=False
                self.in_body=False
                self.in_script=False
                self.title_text=""
                self.editor_scripts=0
                self.csrf_forms=0
            def handle_starttag(self,tag,attrs):
                if tag=="title": self.in_title=True
                if tag=="body": self.in_body=True
                if tag=="script": self.in_script=True
                if tag=="form" and dict(attrs).get("id")=="v161-csrf" and self.in_body:
                    self.csrf_forms+=1
            def handle_endtag(self,tag):
                if tag=="title": self.in_title=False
                if tag=="body": self.in_body=False
                if tag=="script": self.in_script=False
            def handle_data(self,data):
                if self.in_title: self.title_text+=data
                if self.in_body and self.in_script and "const states=new WeakMap();" in data:
                    self.editor_scripts+=1
        parser=LocationParser()
        parser.feed(response.content.decode())
        self.assertIn("صورت فروش",parser.title_text)
        self.assertNotIn("v161-csrf",parser.title_text)
        self.assertEqual(parser.editor_scripts,1)
        self.assertEqual(parser.csrf_forms,1)

    def test_browser_inline_click_cancel_and_save(self):
        import os, shutil
        from urllib.parse import urlsplit, parse_qs
        if os.environ.get("DARMA_BROWSER_TEST")!="1":
            self.skipTest("Browser CI opt-in")
        from playwright.sync_api import sync_playwright
        line=self.line("s3",1,6,150000)
        sync_variant_inventory(line,{n:2 for n in self.colors})
        report_url=reverse("daily_report",args=[self.day.pk])
        edit_url=reverse("daily_sale_edit_v160",args=[line.pk,self.colors["سفید"].pk])
        html=self.client.get(report_url).content.decode()
        data=self.client.get(edit_url,HTTP_X_REQUESTED_WITH="XMLHttpRequest").json()
        self.assertTrue(data["ok"])
        submitted=[]
        errors=[]
        # Serve the real rendered report in Chromium. Its GET payload comes from
        # the real Django endpoint; POST is captured separately from the ORM tests.
        with sync_playwright() as pw:
            chrome=shutil.which("google-chrome") or shutil.which("chromium")
            browser=pw.chromium.launch(headless=True,executable_path=chrome or None,
                args=["--no-sandbox"])
            page=browser.new_page(viewport={"width":1800,"height":1000})
            page.on("pageerror",lambda error: errors.append(str(error)))
            page.on("dialog",lambda dialog: dialog.accept())
            def dispatch(route):
                request=route.request
                parsed=urlsplit(request.url)
                if parsed.netloc=="darma.test" and parsed.path==report_url:
                    route.fulfill(status=200,content_type="text/html; charset=utf-8",body=html)
                elif parsed.netloc=="darma.test" and parsed.path==edit_url:
                    if request.method=="POST":
                        submitted.append(parse_qs(request.post_data or ""))
                        route.fulfill(status=200,json={"ok":True,"changed":True})
                    else:
                        route.fulfill(status=200,json=data)
                elif request.resource_type=="stylesheet":
                    route.fulfill(status=200,content_type="text/css",body=".d-none{display:none!important}")
                else:
                    route.abort()
            page.route("**/*",dispatch)
            page.goto("http://darma.test"+report_url,wait_until="domcontentloaded")
            row=page.locator('.v161-sale-row[data-edit-url="'+edit_url+'"]')
            self.assertEqual(row.count(),1)
            row.locator('[data-inline-action="edit"]').click()
            row.locator('input[data-field="quantity"]').wait_for()
            self.assertEqual(row.locator("input[data-field]").count(),7)
            self.assertEqual(row.locator('input[data-field="quantity"]').input_value(),"2")
            row.locator('[data-inline-action="cancel"]').click()
            self.assertEqual(row.locator("input[data-field]").count(),0)
            row.locator('[data-inline-action="edit"]').click()
            row.locator('input[data-field="quantity"]').fill("1")
            row.locator('input[data-field="gross"]').fill("145000")
            with page.expect_response(lambda response: response.request.method=="POST" and urlsplit(response.url).path==edit_url):
                row.locator('[data-inline-action="save"]').click()
            self.assertEqual(submitted[0]["quantity"],["1"])
            self.assertEqual(submitted[0]["manual_gross"],["145000"])
            self.assertEqual(submitted[0]["reviewed"],["yes"])
            self.assertFalse(errors,errors)
            self.assertEqual(urlsplit(page.url).path,report_url)
            browser.close()
