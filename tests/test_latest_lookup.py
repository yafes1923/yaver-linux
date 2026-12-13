from datetime import date
import unittest

from yaver_linux.network.latest_lookup import dated_release_evidence, launch_order, requested, release_queries


class LatestLookupTests(unittest.TestCase):
    def test_generic_release_request_distinguishes_fastest_generation_and_catalog(self):
        for query in ('son çıkan kamera hangisi','kamera için en yeni model hangisi','safran son kararlı sürüm kaç'):
            self.assertTrue(requested(query),query)
            self.assertNotEqual(release_queries(query,{})[1],query)
        for query in ('en yeni nesil hangisi','en hızlı ekran kartı hangisi'):
            self.assertFalse(requested(query))
        self.assertFalse(dated_release_evidence([{'title':'Geçerli ürünler','text':'Aile 8 ve Aile 9 listesi'}]))
        self.assertFalse(dated_release_evidence([{'title':'Y kamera geliyor','text':'Will arrive later this year.','published':'2026-04-03'}]))
        self.assertTrue(dated_release_evidence([{'title':'Yeni model piyasada','text':'The product was released to shops.','published':'2026-04-03'}]))

    def test_release_order_is_a_complete_named_set_not_numerical_order(self):
        markup=('<table><tr><th>Cam</th><th>700</th><th>800</th><th>900</th></tr>'
                '<tr><th>Release date</th><td>1 Jun 2026</td><td colspan="2">30 May 2026</td></tr></table>')
        names=['Cam 700','Cam 800','Cam 900']
        order=launch_order(markup,'Cam',names,today=date(2026,6,10))
        self.assertEqual(order[0],(date(2026,6,1),'Cam 700'))
        self.assertEqual(order[1][0],order[2][0])
        self.assertEqual(launch_order(markup,'Cam',names,today=date(2026,5,31)),[])
        self.assertEqual(launch_order(markup,'Cam',names+['Cam 950'],today=date(2026,6,10)),[])
