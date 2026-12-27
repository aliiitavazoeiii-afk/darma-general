from datetime import date
from unittest.mock import patch
from django.test import SimpleTestCase, TestCase
from django.core.management import call_command
from django.core.management.base import CommandError
from io import StringIO
from .finance import DIGIKALA_TARIFF_V174_FROM, digikala_fee_for_unit, sale_line_metrics
from .models import Account, AccountEntry, AppSetting, Brand, ProductCode, ProductSize, SaleDay, SaleLine, SaleSnapshot, Size, InventoryMovement


class TariffFormulaTests(SimpleTestCase):
    def test_exact_fees_and_threshold(self):
        for price, expected in ((300000,120780),(500000,173580),(565714,190928),
                                (565715,190929),(700000,236250),(1000000,337500)):
            with self.subTest(price=price):
                self.assertEqual(digikala_fee_for_unit(price,date(2026,12,27),new_tariff=True),expected)

    @patch('core.finance._setting', side_effect=lambda key,default: __import__('decimal').Decimal(default))
    @patch('core.finance.digikala_tariff_v174_start', return_value=date(2026,12,27))
    def test_date_cutover_and_promotions(self, start, setting):
        self.assertEqual(digikala_fee_for_unit(500000,date(2026,12,26)),169800)
        self.assertEqual(digikala_fee_for_unit(500000,date(2026,12,27)),173580)
        self.assertEqual(digikala_fee_for_unit(500000,date(2026,11,26),pack_qty=5),142300)
        self.assertEqual(digikala_fee_for_unit(700000,date(2026,12,26)),236250)


class TariffActivationTests(TestCase):
    def setUp(self):
        brand=Brand.objects.create(name='V174-TEST-BRAND')
        product=ProductCode.objects.create(brand=brand,code='V174-TEST',pack_qty=3)
        size=Size.objects.create(name='V174-M')
        self.ps=ProductSize.objects.create(product=product,size=size,unit_cost=10000)
        self.account,_=Account.objects.get_or_create(key=Account.DIGIKALA,defaults={'title':'دیجی کالا'})
        for key,value in (("digikala_commission_percent",24),("digikala_processing_percent",7),
                          ("digikala_processing_floor",36000),("digikala_floor_taxable_part",18000),
                          ("digikala_vat_percent",10)):
            AppSetting.objects.update_or_create(key=key,defaults={'value':str(value),'label':key})
        AppSetting.objects.filter(key=DIGIKALA_TARIFF_V174_FROM).delete()
        self.inventory_count=InventoryMovement.objects.count()
        self.old=self.make_line(date(2026,12,26))
        self.new=self.make_line(date(2026,12,27),colors=True)
        self.normal=self.make_line(date(2026,12,28))
        self.manual=self.make_line(date(2026,12,29),manual=True)

    def make_line(self,day,colors=False,manual=False):
        line=SaleLine.objects.create(day=SaleDay.objects.create(date=day),product_size=self.ps,
                                     quantity=2,sale_price=500000,inventory_applied_quantity=2)
        SaleSnapshot.objects.create(sale_line=line,pack_qty=3,unit_cost=10000,digikala_fee_unit=169800)
        if colors:
            line.report_edit_data={'colors':{'1':{'quantity':1,'price':500000,'fee':169800},
                                             '2':{'quantity':1,'price':700000,'fee':236250}}}
        if manual:
            line.report_edit_data={'manual':{'0':{'digikala_fee':333333}}}
        line.save(update_fields=['report_edit_data'])
        m=sale_line_metrics(line)
        AccountEntry.objects.create(account=self.account,date=day,delta=m['gross']-m['digikala_fee'],
              title='original',reference=f'sale:{line.pk}:digikala',entry_type='sale')
        return line

    def call(self,apply=False):
        out=StringIO()
        call_command('digikala_tariff_v174',from_date='2026-12-27',apply=apply,stdout=out)
        return out.getvalue()

    def test_preview_apply_and_repeat(self):
        ids=[self.old.pk,self.new.pk,self.normal.pk,self.manual.pk]
        before=[sale_line_metrics(SaleLine.objects.get(pk=i)) for i in ids]
        ledger=list(AccountEntry.objects.order_by('pk').values('pk','delta','title'))
        self.assertIn('PREVIEW_ONLY',self.call())
        self.assertFalse(AppSetting.objects.filter(key=DIGIKALA_TARIFF_V174_FROM).exists())
        self.assertEqual(list(AccountEntry.objects.order_by('pk').values('pk','delta','title')),ledger)
        self.assertIn('TARIFF_V174_ACTIVE',self.call(True))
        after=[sale_line_metrics(SaleLine.objects.get(pk=i)) for i in ids]
        self.assertEqual(after[0],before[0]); self.assertEqual(after[3],before[3])
        self.assertEqual(after[1]['digikala_fee'],173580+236250)
        self.assertEqual(after[2]['digikala_fee'],2*173580)
        for old,new in zip(before,after):
            for k in ('gross','cogs','shorts','packs'): self.assertEqual(old[k],new[k])
        for line,m in zip(ids,after):
            entry=AccountEntry.objects.get(reference=f'sale:{line}:digikala')
            self.assertEqual(entry.delta,m['gross']-m['digikala_fee']); self.assertEqual(entry.title,'original')
        self.assertEqual(InventoryMovement.objects.count(),self.inventory_count)
        self.assertIn('ALREADY_ACTIVE',self.call(True))

    def test_mismatched_ledger_blocks_activation(self):
        AccountEntry.objects.filter(reference=f'sale:{self.normal.pk}:digikala').update(delta=1)
        with self.assertRaises(CommandError): self.call(True)
        self.assertFalse(AppSetting.objects.filter(key=DIGIKALA_TARIFF_V174_FROM).exists())
        self.assertEqual(SaleSnapshot.objects.get(sale_line=self.normal).digikala_fee_unit,169800)
