import os, shutil
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit, parse_qs

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from core.models import SaleDay, TapsiOrder
from core.dateutils import format_jalali

class TapsiCalendarV162Tests(TestCase):
    def setUp(self):
        self.client.force_login(get_user_model().objects.create_user(username="tapsi162"))
        self.day=SaleDay.objects.create(date=date(2026,12,3))
        self.other=SaleDay.objects.create(date=date(2026,12,4))
        self.order=TapsiOrder.objects.create(day=self.day)
        TapsiOrder.objects.create(day=self.day)
        self.previous=SaleDay.objects.create(date=date(2026,11,15))
        TapsiOrder.objects.create(day=self.previous)

    def cells(self,day,scope=None):
        params={"value":format_jalali(day)}
        if scope: params["scope"]=scope
        response=self.client.get(reverse("jalali_picker"),params)
        self.assertEqual(response.status_code,200)
        return {cell["value"]:cell for week in response.json()["weeks"] for cell in week if cell}

    def test_only_real_tapsi_orders_and_month_switch(self):
        cells=self.cells(self.day.date,"tapsi")
        self.assertEqual(cells[format_jalali(self.day.date)]["order_count"],2)
        self.assertTrue(cells[format_jalali(self.day.date)]["has_orders"])
        self.assertFalse(cells[format_jalali(self.other.date)]["has_orders"])
        self.assertEqual(self.cells(self.previous.date,"tapsi")[format_jalali(self.previous.date)]["order_count"],1)
        self.assertNotIn("has_orders",self.cells(self.day.date)[format_jalali(self.day.date)])
        self.order.delete()
        self.assertEqual(self.cells(self.day.date,"tapsi")[format_jalali(self.day.date)]["order_count"],1)
        TapsiOrder.objects.filter(day=self.day).delete()
        self.assertFalse(self.cells(self.day.date,"tapsi")[format_jalali(self.day.date)]["has_orders"])

    def test_browser_picker_and_desktop_alignment(self):
        if os.environ.get("DARMA_BROWSER_TEST")!="1":
            self.skipTest("Browser CI opt-in")
        from playwright.sync_api import sync_playwright
        # Render an actual empty daily page; the order dates come from the DB.
        page_url=reverse("tapsi_home")
        picker_url=reverse("jalali_picker")
        response=self.client.get(page_url,{"date":self.other.date.isoformat()})
        self.assertEqual(response.status_code,200)
        html=response.content.decode()
        self.assertIn('data-calendar-scope="tapsi"',html)
        assets={
            "jalali_picker.js":("static/core/jalali_picker.js","application/javascript"),
            "number_format.js":("static/core/number_format.js","application/javascript"),
            "tapsi_portal_v142.css":("core/static/core/tapsi_portal_v142.css","text/css"),
            "tapsi_portal_v142.js":("core/static/core/tapsi_portal_v142.js","application/javascript"),
        }
        seen=[]
        current_payload=self.client.get(picker_url,{"value":format_jalali(self.other.date),"scope":"tapsi"}).json()
        previous_payload=self.client.get(picker_url,{"value":format_jalali(self.previous.date),"scope":"tapsi"}).json()
        with sync_playwright() as pw:
            chrome=shutil.which("google-chrome") or shutil.which("chromium")
            browser=pw.chromium.launch(headless=True,executable_path=chrome or None,args=["--no-sandbox"])
            page=browser.new_page(viewport={"width":1800,"height":1000})
            def dispatch(route):
                parsed=urlsplit(route.request.url)
                if parsed.netloc=="darma.test" and parsed.path==page_url:
                    route.fulfill(status=200,content_type="text/html; charset=utf-8",body=html)
                elif parsed.netloc=="darma.test" and parsed.path==picker_url:
                    params={k:v[0] for k,v in parse_qs(parsed.query).items()}
                    seen.append(params)
                    payload=previous_payload if params.get("jm")==str(previous_payload["jm"]) else current_payload
                    route.fulfill(status=200,json=payload)
                elif parsed.netloc=="darma.test" and parsed.path.split("/")[-1] in assets:
                    path,kind=assets[parsed.path.split("/")[-1]]
                    route.fulfill(status=200,content_type=kind,body=Path(path).read_text())
                elif route.request.resource_type=="stylesheet":
                    route.fulfill(status=200,content_type="text/css",body=".d-none{display:none!important}.form-control,.form-select{display:block;width:100%}.visually-hidden{position:absolute;width:1px;height:1px;overflow:hidden}")
                else:
                    route.abort()
            page.route("**/*",dispatch)
            page.goto("http://darma.test"+page_url,wait_until="domcontentloaded")
            page.wait_for_function("document.querySelector('#t142-date-picker').dataset.jpReady === '1'")
            page.locator("#t142-date-picker").click()
            green=page.locator('.jp-day.has-orders[data-value="'+format_jalali(self.day.date)+'"]')
            green.wait_for()
            self.assertIn("2",green.inner_text())
            self.assertEqual(seen[-1]["scope"],"tapsi")
            self.assertEqual(page.locator('.jp-day.has-orders[data-value="'+format_jalali(self.other.date)+'"]').count(),0)
            page.locator('.jp-nav').first.click()
            page.locator('.jp-day.has-orders[data-value="'+format_jalali(self.previous.date)+'"]').wait_for()
            page.locator('.jp-nav').last.click()
            green.wait_for()
            green.click()
            self.assertEqual(page.locator("#t142-date-picker").input_value(),format_jalali(self.day.date))
            controls=["#t142-query","#t142-size","#t150-price","#t142-qty","#t142-add"]
            rects=[page.locator(selector).bounding_box() for selector in controls]
            self.assertLess(max(rect["y"] for rect in rects)-min(rect["y"] for rect in rects),2,rects)
            self.assertLess(max(rect["height"] for rect in rects)-min(rect["height"] for rect in rects),2,rects)
            page.set_viewport_size({"width":390,"height":844})
            page.wait_for_timeout(100)
            self.assertTrue(page.locator("#t150-price").is_visible())
            self.assertTrue(page.locator("#t142-add").is_visible())
            browser.close()
