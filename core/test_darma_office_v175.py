from datetime import date
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.db.models import Sum

from .dateutils import format_jalali
from .inventory_operations_v15 import _stock_snapshot_for_operations
from .inventory_valuation_v17 import finished_inventory_value_v17
from .models import Brand, Color, InventoryMovement, Size, StockBalance, StockLocation, StockTransfer


class DarmaOfficeTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="office-v175")
        self.client.force_login(self.user)
        self.darma = Brand.objects.create(name="دارما")
        self.takvin = Brand.objects.create(name="تکوین")
        self.novani = Brand.objects.create(name="Novani")
        self.size = Size.objects.create(name="M")
        self.color = Color.objects.create(name="مشکی")
        self.home = StockLocation.objects.create(key="home", title="خانه")
        self.warehouse = StockLocation.objects.create(key="khorshid", title="خورشید")
        self.office, _ = StockLocation.objects.get_or_create(key="office", defaults={"title": "دفتر"})
        for brand, loc, qty in [(self.darma, self.home, 10), (self.darma, self.warehouse, 50),
                                (self.darma, self.office, 20), (self.takvin, self.home, 12),
                                (self.novani, self.home, 7)]:
            StockBalance.objects.create(brand=brand, size=self.size, color=self.color,
                                        location=loc, qty=qty)

    def stock(self, loc, brand=None):
        return StockBalance.objects.filter(brand=brand or self.darma, size=self.size,
            color=self.color, location=loc).aggregate(n=Sum("qty"))["n"] or 0

    def inventory(self, brand=None, **params):
        return self.client.get(reverse("inventory_stock"), {"brand": (brand or self.darma).pk, **params})

    def test_navy_stripe_omitted_from_darma_forms_only(self):
        navy = Color.objects.create(name="راه راه سرمه‌ای")
        plain = Color.objects.create(name="راه راه")
        for brand in (self.darma, self.takvin, self.novani):
            for color in (navy, plain):
                StockBalance.objects.create(brand=brand, size=self.size, color=color,
                                            location=self.home, qty=4)
        page = self.client.get(reverse("inventory_operations"))
        self.assertNotContains(page, f'id="transfer-color-{navy.pk}"')
        self.assertContains(page, f'id="transfer-color-{plain.pk}"')
        self.assertNotContains(page, f'id="adjust-{self.darma.pk}-{navy.pk}"')
        self.assertContains(page, f'id="adjust-{self.darma.pk}-{plain.pk}"')
        for brand in (self.takvin, self.novani):
            self.assertContains(page, f'id="adjust-{brand.pk}-{navy.pk}"')
        self.assertEqual(self.inventory().context["grand_qty"], 88)

    def test_darma_display_order_keeps_hidden_stock_in_every_total(self):
        names = ["زرد", "برعکس سفید", "خرسی آبی", "راه راه", "طوسی", "راه راه سرمه‌ای",
                 "کبریتی مشکی", "پلنگی", "راه راه قرمز", "خرسی صورتی", "برعکس مشکی"]
        for name in names:
            color = Color.objects.create(name=name)
            for loc in (self.home, self.office, self.warehouse):
                StockBalance.objects.create(brand=self.darma, size=self.size, color=color,
                                            location=loc, qty=1)
        expected = ["مشکی", "طوسی", "راه راه", "راه راه قرمز", "برعکس سفید",
                    "برعکس مشکی", "خرسی آبی", "خرسی صورتی", "زرد"]
        with patch("core.inventory_v20.darma_cost_for", return_value=80000):
            for loc, qty in (("", 113), ("home", 21), ("office", 31), ("khorshid", 61)):
                page = self.inventory(location=loc)
                self.assertEqual([row["color"].name for row in page.context["rows"]], expected)
                self.assertEqual(page.context["grand_qty"], qty)
                self.assertEqual(page.context["grand_value"], qty * 80000)

    def test_cards_grand_total_and_brand_isolation(self):
        with patch("core.inventory_v20.darma_cost_for", return_value=80000):
            all_stock = self.inventory()
            self.assertEqual(all_stock.status_code, 200)
            self.assertEqual(all_stock.context["grand_qty"], 80)
            self.assertEqual(all_stock.context["grand_value"], 80 * 80000)
            self.assertEqual({r["key"]: r["qty"] for r in all_stock.context["location_cards"]},
                             {"home": 10, "office": 20, "khorshid": 50})
            self.assertNotContains(all_stock, "رنگ / مدل جدید دارما")
            for key, qty in (("home", 10), ("office", 20), ("khorshid", 50)):
                r = self.inventory(location=key)
                self.assertEqual(r.context["grand_qty"], qty)
                self.assertEqual(r.context["grand_value"], qty * 80000)
            for brand, qty in ((self.takvin, 12), (self.novani, 7)):
                r = self.inventory(brand, location="office")
                self.assertEqual(r.context["grand_qty"], qty)
                self.assertEqual(r.context["location_cards"], [])
                self.assertContains(r, "رنگ / مدل جدید")

    def move(self, qty, direction="warehouse_to_office", ajax=True):
        return self.client.post(reverse("inventory_operations"), {
            "action": "transfer", "brand": self.darma.pk, "size": self.size.pk,
            "date": format_jalali(date(2026, 12, 28)), "direction": direction,
            f"qty_{self.color.pk}": qty,
        }, **({"HTTP_X_REQUESTED_WITH": "XMLHttpRequest"} if ajax else {}))

    def test_transfer_atomicity_and_capital_neutral(self):
        before = finished_inventory_value_v17()
        response = self.move(15)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(response.json()["ok"])
        self.assertEqual((self.stock(self.home), self.stock(self.warehouse), self.stock(self.office)),
                         (10, 35, 35))
        self.assertEqual(finished_inventory_value_v17(), before)
        snap = response.json()["stock_snapshot"][f"{self.darma.pk}:{self.size.pk}:{self.color.pk}"]
        self.assertEqual(snap, {"home": 10, "khorshid": 35, "office": 35, "total": 80})
        self.assertEqual(self.move(99).status_code, 400)
        self.assertEqual(StockTransfer.objects.count(), 1)
        self.assertEqual(self.stock(self.warehouse), 35)
        self.assertEqual(self.move(5, "office_to_home", ajax=False).status_code, 302)
        self.assertEqual(self.stock(self.home), 15)
        self.assertEqual(self.stock(self.office), 30)
        t = StockTransfer.objects.get(from_location=self.warehouse, to_location=self.office)
        self.client.post(reverse("inventory_transfer_update", args=[t.pk]), {"qty": 10})
        t.refresh_from_db()
        self.assertEqual(t.qty, 10)
        self.assertEqual((self.stock(self.home), self.stock(self.warehouse), self.stock(self.office)),
                         (15, 40, 25))
        self.assertEqual(finished_inventory_value_v17(), before)
        self.assertEqual(self.stock(self.home, self.takvin), 12)
        self.assertEqual(self.stock(self.home, self.novani), 7)

    def test_office_adjustment_preview_then_confirm(self):
        before = finished_inventory_value_v17()
        from .darma_cost_v55 import darma_cost_for
        cost = darma_cost_for()
        r = self.client.post(reverse("inventory_operations"), {
            "action": "adjust", "brand": self.darma.pk, "size": self.size.pk,
            "date": format_jalali(date(2026, 12, 28)), "location": self.office.pk,
            f"target_{self.darma.pk}_{self.color.pk}": 25,
        })
        if r.status_code != 200:
            from django.contrib.messages import get_messages
            self.fail(f"Preview HTTP {r.status_code}: {[str(m) for m in get_messages(r.wsgi_request)]}")
        self.assertEqual(self.stock(self.office), 20)
        token = r.context["token"]
        self.assertEqual(self.client.post(reverse("inventory_operations"), {
            "action": "adjust_confirm", "reviewed": "yes", "preview_token": token
        }).status_code, 302)
        self.assertEqual(self.stock(self.office), 25)
        self.assertEqual(self.stock(self.warehouse), 50)
        self.assertEqual(finished_inventory_value_v17() - before, 5 * cost)
        self.assertEqual(InventoryMovement.objects.filter(location=self.office, delta=5).count(), 1)
        self.client.post(reverse("inventory_operations"), {
            "action": "adjust", "brand": self.takvin.pk, "size": self.size.pk,
            "location": self.office.pk, f"target_{self.takvin.pk}_{self.color.pk}": 99,
        })
        self.assertEqual(self.stock(self.office, self.takvin), 0)
