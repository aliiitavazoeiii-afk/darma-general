from datetime import date
from decimal import Decimal
from django.contrib.auth import get_user_model
from django.db import transaction
from django.test import TestCase
from django.urls import reverse
from core.dateutils import format_jalali
from core.material_flow import (transfer_fabric_to_tailor, transfer_elastic_to_tailor,
    update_fabric_stock, delete_fabric_stock, update_elastic_group, delete_elastic_group,
    _consume_rows)
from core.production_fabric_auto_v147 import sync_sheet_auto_fabric, reverse_sheet_auto_fabric
from core.models import (Brand, RawMaterialStock, MaterialReportBlock, TailorDeliveryHistory,
    BusinessPayment, DigikalaSettlement, ExcelManualRow, WholesaleCustomer, WholesaleReceipt,
    MaterialReportFabricTransfer, TailorBalanceEntry)

class TailorHandoffV158Tests(TestCase):
    def setUp(self):
        self.client.force_login(get_user_model().objects.create_user(username="history158"))
        self.brand=Brand.objects.create(name="دارما")
        self.fabric=RawMaterialStock.objects.create(kind="fabric",location="warehouse",
            material_key="black",title="مشکی",quantity=20,unit_price=2000000,note="طاقه انبار")
        self.elastic=RawMaterialStock.objects.create(kind="elastic",location="warehouse",
            material_key="black",variant="16",title="مشکی",quantity=8,unit_price=2500000)
        self.person=ExcelManualRow.objects.create(section="persons",title="خیاط",amount=-40000000)

    def test_manual_delivery_edit_delete_and_consumption_not_duplicated(self):
        target=transfer_fabric_to_tailor(self.fabric.pk,5)
        transfer_fabric_to_tailor(self.fabric.pk,2)
        update_fabric_stock(target.pk,quantity=6,note="اصلاح")
        _consume_rows("fabric","black","",1)
        self.assertEqual(TailorDeliveryHistory.objects.count(),3)
        delete_fabric_stock(target.pk)
        qs=TailorDeliveryHistory.objects.order_by("pk")
        self.assertEqual(list(qs.values_list("event",flat=True)),["delivery","delivery","edit","delete"])
        self.assertEqual(list(qs.values_list("delta",flat=True)),[Decimal(5),Decimal(2),Decimal(-1),Decimal(-5)])
        self.assertEqual(qs.values("reference").distinct().count(),1)
        self.fabric.refresh_from_db()
        self.assertEqual(self.fabric.quantity,Decimal(19))
        self.person.refresh_from_db()
        self.assertEqual(self.person.amount,-40000000)
        self.assertEqual(TailorBalanceEntry.objects.count(),0)
        self.assertContains(self.client.get(reverse("tailor_delivery_history"),{"kind":"fabric"}),"اصلاح")
        self.assertNotContains(self.client.get(reverse("tailor_delivery_history"),{"kind":"elastic"}),"طاقه انبار")
        self.assertEqual(self.client.post(reverse("tailor_delivery_history")).status_code,405)

    def test_elastic_group_reference_and_rollback(self):
        transfer_elastic_to_tailor("black","مشکی",3,0)
        update_elastic_group(location="tailor",material_key="black",title="مشکی",qty16=2,qty25=0,price16=2500000,price25=0)
        delete_elastic_group(location="tailor",material_key="black",title="مشکی")
        qs=TailorDeliveryHistory.objects.order_by("pk")
        self.assertEqual(list(qs.values_list("delta",flat=True)),[Decimal(3),Decimal(-1),Decimal(-2)])
        self.assertEqual(len(set(qs.values_list("reference",flat=True))),1)
        self.elastic.refresh_from_db()
        self.assertEqual(self.elastic.quantity,Decimal(8))
        try:
            with transaction.atomic():
                transfer_elastic_to_tailor("black","مشکی",2,0)
                raise ValueError("rollback")
        except ValueError:
            pass
        self.assertEqual(TailorDeliveryHistory.objects.count(),3)
        self.elastic.refresh_from_db()
        self.assertEqual(self.elastic.quantity,Decimal(8))

    def test_sheet_once_code_edit_and_reverse(self):
        block=MaterialReportBlock.objects.create(date=date(2026,12,1),brand=self.brand,
            input_data={"_meta":{"auto_fabric_transfer_v147":True},"black":{"weight":"5","fabric_code":"N1"}})
        sync_sheet_auto_fabric(block)
        sync_sheet_auto_fabric(block)
        self.assertEqual(TailorDeliveryHistory.objects.count(),1)
        block.input_data["black"]["fabric_code"]="N2"
        sync_sheet_auto_fabric(block)
        block.input_data["black"]["weight"]="7"
        sync_sheet_auto_fabric(block)
        reverse_sheet_auto_fabric(block)
        events=list(TailorDeliveryHistory.objects.order_by("pk"))
        self.assertEqual([x.event for x in events],["delivery","edit","edit","delete"])
        self.assertEqual([x.delta for x in events],[Decimal(5),Decimal(0),Decimal(2),Decimal(-7)])
        self.assertEqual(events[1].previous_code,"N1")
        self.assertEqual(events[1].fabric_code,"N2")
        self.assertFalse(MaterialReportFabricTransfer.objects.exists())
        self.fabric.refresh_from_db()
        self.assertEqual(self.fabric.quantity,Decimal(20))

class PersonHistoryV158Tests(TestCase):
    def setUp(self):
        self.client.force_login(get_user_model().objects.create_user(username="person158"))
        self.person=ExcelManualRow.objects.create(section="persons",title="مشتری اول",amount=1000)
        self.tailor=ExcelManualRow.objects.create(section="persons",title="خیاط",amount=-300)
        customer=WholesaleCustomer.objects.create(name="مشتری اول",account_row=self.person)
        self.when=date(2026,12,1)
        for key,amount in [(f"person:{self.person.pk}",400),("tailor",600),("pedram",300),(f"person:{self.tailor.pk}",100)]:
            BusinessPayment.objects.create(date=self.when,payee=key,amount=amount,note="پرداخت واقعی")
        BusinessPayment.objects.create(date=date(2026,11,30),payee=f"person:{self.person.pk}",amount=200)
        WholesaleReceipt.objects.create(customer=customer,date=self.when,amount=500,note="تسویه نقدی")
        DigikalaSettlement.objects.create(source="digikala",date=self.when,amount=700)
        self.url=reverse("person_payment_history")

    def test_person_date_kind_and_read_only(self):
        before=list(ExcelManualRow.objects.order_by("pk").values_list("pk","amount"))
        params={"person":f"person:{self.person.pk}","start":format_jalali(self.when),"end":format_jalali(self.when)}
        r=self.client.get(self.url,params)
        self.assertEqual(r.status_code,200)
        self.assertEqual((r.context["payment_total"],r.context["receipt_total"]),(400,500))
        self.assertContains(r,"تسویه نقدی")
        r=self.client.get(self.url,{**params,"kind":"receipt"})
        self.assertEqual((r.context["payment_total"],r.context["receipt_total"]),(0,500))
        r=self.client.get(self.url,{"person":"tailor"})
        self.assertEqual((r.context["payment_total"],r.context["receipt_total"]),(1000,0))
        r=self.client.get(self.url,{"person":"platform:digikala"})
        self.assertEqual((r.context["payment_total"],r.context["receipt_total"]),(0,700))
        self.assertEqual(before,list(ExcelManualRow.objects.order_by("pk").values_list("pk","amount")))
        self.assertEqual(BusinessPayment.objects.count(),5)
        self.assertEqual(WholesaleReceipt.objects.count(),1)
        self.assertEqual(DigikalaSettlement.objects.count(),1)
        self.assertEqual(self.client.post(self.url).status_code,405)

    def test_totals_not_limited_to_page_and_invalid_filter(self):
        BusinessPayment.objects.bulk_create([BusinessPayment(date=self.when,payee="tailor",amount=10) for _ in range(70)])
        r=self.client.get(self.url,{"person":"tailor","page":2})
        self.assertEqual(r.context["payment_total"],1700)
        self.assertEqual(r.context["page"].paginator.count,73)
        r=self.client.get(self.url,{"person":"missing"})
        self.assertTrue(r.context["error"])
        self.assertEqual((r.context["payment_total"],r.context["receipt_total"]),(0,0))
