from unittest import TestCase
from datetime import date
from .reconcile167 import dates,match


class ReconcileTests(TestCase):
    def test_exact(self):
        def get(*args,**kwargs):
            return dict(data=dict(pager=dict(page=1,total_pages=1,total_rows=2),items=[
                dict(order_item_id=i, quantity=2, commitment_date="2026-12-19T00:00:00+03:30",product_variant_id=i)
                for i in [1,2]]))
        rows=[dict(pk=i,total=i,due=0,tomorrow=None) for i in (1,2)]
        dates(rows,date(2026,12,18),get)
        self.assertIsNone(rows[0]['tomorrow'])
        self.assertEqual(rows[1]['tomorrow'],2)
        rows[1]['tomorrow']=1
        dates(rows,date(2026,12,18),get)
        self.assertIsNone(rows[1]['tomorrow'])

    def test_labels(self):
        title='شورت زنانه دارما مدل PACK-5 مجموعه 5 عددی | 40-42'
        catalog={('pack5','XL',5):['pack5 / XL']}
        self.assertEqual(match(title,catalog),'pack5 / XL')
        self.assertFalse(match(title.replace('دارما','تکوین'),catalog))
        self.assertFalse(match(title.replace('5 عددی','4 عددی'),catalog))
