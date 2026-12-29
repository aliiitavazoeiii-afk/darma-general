from datetime import date,timedelta
from unittest import TestCase
from .forecast179 import estimate,project,timeline,eligible,reasons
K=('pink','XL')

class Forecast(TestCase):
    def test_promo(self):
        day=date(2026,12,23)
        self.assertEqual(estimate({date(2026,11,21):{K:2},date(2026,12,5):{K:999},day:{K:700}},day),({K:1},2))
    def test_known_not_added_twice(self):
        self.assertEqual(project(10,3,[1,4,2],3),[9,5,2,-1])
    def test_transfer(self):
        r=timeline({K:dict(office=1,khorshid=20,home=70)},{K:2},{},3,'both')[0]
        self.assertEqual((r['action'],r['qty'],r['transfer']),('انتقال',21,6))
    def test_day_filter(self):
        stock={K:dict(office=8,home=50)}
        a,b=[timeline(stock,{K:2},{},d,'both')[0] for d in (3,4)]
        self.assertEqual((a['risk'],b['risk'],b['out']),(False,True,4))
    def test_day_after(self):
        r=timeline({K:dict(office=6)},{K:1},{K:[2,1,3]},3,'both')[0]
        self.assertEqual(r['out'],2)
    def test_zero(self):
        self.assertEqual(timeline({K:dict(office=0)},{K:.5},{},3,'both')[0]['due'],0)
    def test_guard(self):
        r=dict(active=True,id=8,warehouse_stock=0,on_the_way_stock=0)
        self.assertTrue(eligible(r))
        for x in [dict(warehouse_stock=None),dict(active=False),dict(on_the_way_stock=1)]:
            self.assertFalse(eligible(dict(r,**x)))
        idx={K:dict(known=True,qty=3,orders=[0,0,1],seq=[3,2,1],rate=1)}
        self.assertFalse(reasons({K:2},idx,'confirmed'))
        self.assertTrue(reasons({K:2},idx,'forecast'))
        self.assertFalse(reasons({K:3},{},'confirmed'))

    def test_office_empty_source_priority(self):
        for office,warehouse,home,src,qty in [(0,2,15,'خورشید',2),(-1,0,3,'خانه',3),
                (0,-1,8,'خانه',4),(0,0,0,'',0),(1,0,8,'خانه',3)]:
            r,=timeline({K:dict(office=office,khorshid=warehouse,home=home)},{K:1},{},3,'both')
            self.assertEqual((r['missing'],r['source'],r['transfer']),(office<=0,src,qty))
            self.assertEqual(r['qty'],office+warehouse)

    def test_without_history(self):
        r,=timeline({K:dict(office=0,home=8)},{},{},4,'both')
        self.assertEqual((r['missing'],r['source'],r['transfer']),(True,'خانه',1))
