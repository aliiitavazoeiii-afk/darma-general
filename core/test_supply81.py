from tempfile import TemporaryDirectory
from pathlib import Path
from unittest.mock import patch
from django.test import SimpleTestCase
from . import supply_v81 as api


class SupplyTest(SimpleTestCase):
    def test_shared(self):
        rows = [dict(code=i, recipe={'white':1}, sold=28, open=1, free=0, hold=False) for i in range(2)]
        api.allocate(rows, {'white':7}, 300, 2)
        self.assertEqual(sum(r['plan'] for r in rows), 3)
        api.allocate(rows, {'white':700}, 3, 2)
        self.assertEqual(sum(r['plan'] for r in rows), 1)
        api.allocate(rows, {'white':1}, 300, 2)
        self.assertEqual(sum(r['plan'] for r in rows), 0)

    def test_duplicate(self):
        with self.assertRaises(ValueError):
            api.indexed([dict(id=1),dict(id=1)], 'id')

    def test_sync(self):
        def fake(url, **kw):
            if 'metadata' in url:
                return dict(data=dict(summary_statistics=dict(totalCommitments=5)))
            if 'inventories' in url:
                items = [dict(product_variant_id=1, available=0, marketplace_seller_stock=0, reserve=0)]
            else:
                items = [dict(variantId=1, commitment=dict(all=4 if 'search' in url else 5,
                                                           today=1, delayed=1, nextDays=3))]
            return dict(data=dict(items=items,pager=dict(total_pages=1)))
        with TemporaryDirectory() as d, patch.object(api,'ROOT',Path(d)), patch.object(api,'get_json',side_effect=fake):
            api.collect()
            snap = api.read('latest.json')
            self.assertTrue(snap['ready'])
            self.assertEqual(snap['rows'][0]['tomorrow'],2)
            self.assertEqual(snap['rows'][0]['free'],0)
            with patch.object(api,'get_json',side_effect=TimeoutError('secret')):
                api.collect()
                snap = api.read('latest.json')
                self.assertFalse(snap['ready'])
                self.assertNotIn('secret',str(snap))
