from django.test import TestCase
from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone
from core.dateutils import format_jalali
from core.models import Brand, Size, Color, StockLocation, StockBalance, InventoryAdjustment, InventoryHistoryEvent

class InventorySafetyTests(TestCase):
    def setUp(self):
        self.client.force_login(get_user_model().objects.create_user(username="inventory157"))
        self.brand = Brand.objects.create(name="دارما")
        self.size = Size.objects.create(name="M")
        self.color = Color.objects.create(name="مشکی")
        self.loc = StockLocation.objects.create(key="home", title="خانه")
        self.balance = StockBalance.objects.create(brand=self.brand, size=self.size, color=self.color, location=self.loc, qty=100)
        self.url = reverse("inventory_operations")
        self.data = {"action":"adjust","brand":self.brand.pk,"size":self.size.pk,"location":self.loc.pk,
            "date":format_jalali(timezone.localdate()), f"target_{self.brand.pk}_{self.color.pk}":"2"}

    def test_preview_then_confirm_and_no_repeat(self):
        response = self.client.post(self.url, self.data)
        self.assertEqual(response.status_code, 200)
        self.balance.refresh_from_db()
        self.assertEqual(self.balance.qty, 100)
        token = response.context["token"]
        post = {"action":"adjust_confirm","preview_token":token,"reviewed":"yes"}
        self.client.post(self.url, post)
        self.balance.refresh_from_db()
        self.assertEqual(self.balance.qty, 2)
        self.client.post(self.url, post)
        self.assertEqual(InventoryAdjustment.objects.count(), 1)

    def test_stale_preview_and_unconfirmed_post(self):
        token = self.client.post(self.url,self.data).context["token"]
        self.client.post(self.url, {"action":"adjust_confirm","preview_token":token})
        self.balance.refresh_from_db()
        self.assertEqual(self.balance.qty,100)
        StockBalance.objects.filter(pk=self.balance.pk).update(qty=99)
        self.client.post(self.url, {"action":"adjust_confirm","preview_token":token,"reviewed":"yes"})
        self.balance.refresh_from_db()
        self.assertEqual(self.balance.qty,99)
        self.assertEqual(InventoryAdjustment.objects.count(),0)

    def test_settings_cannot_overwrite_quantity(self):
        self.client.post(reverse("settings_stock"), {"brand":self.brand.pk, f"home_{self.color.pk}_{self.size.pk}":"0"})
        self.balance.refresh_from_db()
        self.assertEqual(self.balance.qty,100)

    def test_history_is_get_only_and_filterable(self):
        InventoryHistoryEvent.objects.create(source="movement", event="legacy", kind="transfer", object_id=1,
            brand="دارما",size="M",color="مشکی",location="home",new_value=20,reference="manual-transfer:1",occurred_at=timezone.now())
        self.assertContains(self.client.get(reverse("inventory_history"),{"kind":"transfer"}), "manual-transfer:1")
        self.assertNotContains(self.client.get(reverse("inventory_history"),{"kind":"sale"}), "manual-transfer:1")
        self.assertEqual(self.client.post(reverse("inventory_history")).status_code,405)
