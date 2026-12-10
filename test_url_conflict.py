import unittest
import media_watch as w

SAMPLE=b'''observed_at,retrieved_at,title,url
2026-09-10T09:00:00Z,2026-09-10T09:04:00Z,Fictional observatory moves the spring telescope schedule,https://north.example/news
2026-09-10T10:00:00Z,2026-09-10T10:05:00Z,Fictional travel bureau guides local visitors this spring,https://north.example/news?utm_source=entry
2026-09-10T09:30:00Z,2026-09-10T09:34:00Z,Fictional observatory moves the spring telescope schedule,https://south.example/region
'''
SETTINGS=dict(start="2026-09-10T00:00:00Z",end="2026-09-11T00:00:00Z",as_of="2026-09-11T00:00:00Z",topic="telescope",source="")


class URLConflict(unittest.TestCase):
    def report(self,**settings):
        items,src=w.load(SAMPLE,"fictional-csv")
        return w.analyze(items,src,{**SETTINGS,**settings},SAMPLE)

    def test_conflict_is_diagnosed_before_title_filter(self):
        out,headlines=self.report()
        self.assertEqual(out["counts"]["visible_topic_rows"],2)
        self.assertEqual(out["counts"]["unique_article_urls"],1)
        self.assertEqual(out["counts"]["possible_syndication_groups"],0)
        self.assertEqual(out["identity_diagnostics"]["matching_urls_withheld_for_conflicting_titles"],1)
        self.assertEqual(out["identity_diagnostics"]["conflicting_urls_in_visible_source_window"],1)
        page=w.render(out,headlines)
        self.assertIn("Fictional CSV rehearsal; not actual publisher coverage",page)
        self.assertNotIn('href="https://south.example/',page)

    def test_unfiltered_inventory_keeps_url_but_not_group(self):
        actual,_=self.report(topic="")
        self.assertEqual(actual["counts"]["unique_article_urls"],2)
        self.assertEqual(actual["counts"]["duplicate_url_changed_title_rows"],1)
        self.assertEqual(actual["counts"]["possible_syndication_groups"],0)
        self.assertEqual(actual["identity_diagnostics"]["matching_urls_withheld_for_conflicting_titles"],0)

    def test_post_cutoff_title_cannot_change_earlier_results(self):
        modified=SAMPLE.replace(b"2026-09-10T10:05:00Z",b"2026-09-11T02:05:00Z")
        items,src=w.load(modified,"fictional-csv")
        result,_=w.analyze(items,src,SETTINGS,modified)
        self.assertEqual(result["identity_diagnostics"]["conflicting_urls_in_visible_source_window"],0)
        self.assertEqual(result["counts"]["unique_article_urls"],2)
        self.assertEqual(result["counts"]["possible_syndication_groups"],1)
