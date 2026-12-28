from datetime import date, timedelta
from unittest import TestCase
from .assistant_plan import rates, shortage_rows, elastic_plan


class PlanTests(TestCase):
    def test_blacks_and_zeros(self):
        day = date(2026,12,23)
        rate, n = rates({date(2026,11,21):{"p":2}, date(2026,12,10):{"p":999},
                         day:{"p":100}},day)
        self.assertEqual((rate,n), ({"p":1},2))

    def test_shared_cut(self):
        sizes = {("pink","M"):2, ("pink","XL"):4}
        row, = shortage_rows(sizes, {k:2 for k in sizes}, {"pink":[dict(left=12)]}, {})
        self.assertEqual([x["due"] for x in row["items"]],[1,2])
        self.assertEqual(row["short"],10)

    def test_actions(self):
        for where, action in [("tailor","هماهنگی برش"),("warehouse","تحویل پارچه به خیاط"),
                              ("depot","تحویل پارچه به خیاط"),("check","بررسی پارچه"),("", "بررسی خرید پارچه")]:
            row, = shortage_rows({}, {("r","L"):1}, {}, {"r":{where:5}})
            self.assertEqual(row["action"], action)

    def test_elastic(self):
        k=("red","16")
        d=date(2026,12,28)
        self.assertEqual(elastic_plan({k:5},{k:.5},d,7)[0]["order"],d+timedelta(days=3))
        self.assertIsNone(elastic_plan({k:5},{},d,7)[0]["order"])
