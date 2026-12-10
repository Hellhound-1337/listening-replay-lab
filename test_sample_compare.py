import csv
import io
import unittest
import sample_compare as s
import media_watch as m

def packet(records):
    f=io.StringIO()
    w=csv.writer(f);w.writerow(m.HEADER);w.writerows(records)
    return f.getvalue().encode()

def row(path,title,recv='2026-10-02T01:00:00Z',host='media.example'):
    return ('2026-10-01T12:00:00Z',recv,title,'https://'+host+'/'+path)

D={'start':'2026-10-01T00:00:00Z','end':'2026-10-02T00:00:00Z','as_of':'2026-10-02T02:00:00Z','topic':'library'}

class Comparison(unittest.TestCase):
    def test_strict_shared_independent_and_disputed(self):
        a=packet([row('shared?utm_source=x','Library program'),row('l','Library hours'),
                  row('changed','Library renovations'),row('late','Library opening','2026-10-02T08:00:00Z')])
        b=packet([row('shared','Library program'),row('r','Library records',host='second.example'),
                  row('changed','Sports renovations')])
        r=s.compare((a,'fictional-csv'),(b,'fictional-csv'),D)
        self.assertEqual((r['common_stable_urls'],r['left_only'],r['right_only'],r['retained_union']),(1,1,1,3))
        self.assertEqual(r['cross_sample_title_conflict_count'],1)
        self.assertEqual(r['right']['publisher_counts'],{'media.example':1,'second.example':1})
        self.assertNotIn('renovations',m.canonical(r).decode())
        self.assertNotIn('https://',m.canonical(r).decode())

    def test_mixed_does_not_mutate_either_inventory_or_claim_overlap(self):
        a=packet([row('shared','Library program')]); b=packet([row('shared','Warning update')])
        r=s.compare((a,'fictional-csv'),(b,'csv'),D)
        self.assertTrue(r['mixed_fictional_real_rehearsal'])
        self.assertEqual(r['left']['strict_unique_urls'],1)
        self.assertEqual(r['right']['strict_unique_urls'],0)
        self.assertIsNone(r['union_ambiguous_url_count'])
        self.assertIsNone(r['common_stable_urls'])
        self.assertEqual(r['right']['sample_status'],'no matching evidence')
        with self.assertRaises(ValueError):s.compare((a,'fictional-csv'),(a,'csv'),D)

    def test_stale_is_age_not_coverage_or_outage(self):
        a=packet([row('a','Library report')]); b=packet([row('b','Library reopening')])
        r=s.compare((a,'fictional-csv'),(b,'fictional-csv'),{**D,'as_of':'2026-10-04T02:00:00Z'})
        self.assertEqual(r['left']['sample_status'],'stale sample')
        self.assertEqual(r['left']['receipt_age_seconds'],176400)
        with self.assertRaises(ValueError):s.compare((a,'fictional-csv'),(b,'fictional-csv'),{**D,'end':'2026-10-20T00:00:00Z'})
