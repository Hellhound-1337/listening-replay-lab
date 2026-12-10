from datetime import datetime,timezone
from fractions import Fraction
import json
import unittest
from urllib.parse import parse_qs,urlsplit

import federal_register as fr
import institutional_compare as inst

START='2026-11-25'
END='2026-12-09'
STAMP='2026-12-09T03:11:14Z'
URL='https://www.federalregister.gov/documents/2026/11/26/2026-21001/electricity-outlook'
EURL='https://www.eia.gov/todayinenergy/detail.php?id=1'

def packed():
    body={'count':2,'total_pages':1,'results':[
        {'document_number':'2026-21001','html_url':URL,'publication_date':'2026-11-26','title':'Electricity storage outlook'},
        {'document_number':'2026-21002','html_url':URL.replace('21001','21002'),'publication_date':'2026-11-26','title':'Electrification research'}
    ]}
    return fr.normalize(json.dumps(body).encode(),START,END,datetime(2026,12,9,3,11,14,tzinfo=timezone.utc))

class TestInstitutional(unittest.TestCase):
    def test_narrow_endpoint_and_nonstrict_http_contents_are_not_guessed(self):
        parsed=parse_qs(urlsplit(fr.trial_endpoint(START,END)).query)
        self.assertEqual(parsed['conditions[agencies][]'],['energy-department'])
        self.assertEqual(parsed['conditions[publication_date][lte]'],['2026-12-08'])
        self.assertNotIn('conditions[term]',parsed)
        self.assertEqual(parsed['fields[]'],list(fr.PROJECTION))
        with self.assertRaises(ValueError):fr.normalize(b'{"count":30,"total_pages":2,"results":[]}',START,END,datetime.now())
        with self.assertRaises(ValueError):fr.record(dict(document_number='2026-21001',publication_date='2026-11-26',
            title='Long enough',html_url=URL.replace('/26/','/27/')),START,END)

    def test_lexical_discrimination_and_bounded_counts_separate(self):
        f=packed()
        e={'fetched_at':'2026-12-08T00:00:00Z','payload_sha256':'e'*64,'input_items':4,'skipped':0,
           'records':[['2026-11-26T04:00:00Z','Electricity-storage outlook',EURL],
             ['2026-11-26T04:00:00Z','Electricity storage outlook',EURL],
             ['2026-11-26T04:00:00Z','Unrelated headline',EURL+'2'],
             ['2026-11-26T04:00:00Z','Electricity storage outlook',EURL+'2']]}
        r,h=inst.report(e,f,START,END,STAMP,'Electricity storage')
        self.assertIsNone(r['merged_denominator'])
        self.assertIsNone(r['sentiment'])
        self.assertEqual((r['sources']['eia']['matching_records'],r['sources']['fr']['matching_records']),(1,1))
        self.assertEqual(r['sources']['eia']['identity_conflicts'],1)
        self.assertFalse(r['sources']['eia']['fresh_by_24h'])
        first=r['sources']['fr']['daily'][0]
        self.assertIsNone(first['retained'])
        self.assertIsNone(first['topic_matches'])
        self.assertEqual(r['sources']['fr']['daily'][1]['retained'],2)
        no_match,_=inst.report(e,f,START,END,STAMP,'absent term')
        self.assertEqual(no_match['sources']['fr']['daily'][1]['topic_matches'],0)
        payload=json.dumps(r)
        self.assertNotIn(URL,payload)
        self.assertNotIn('Electricity storage outlook',payload)
        early,_=inst.report(None,f,START,END,'2026-12-09T03:11:13Z','electricity')
        self.assertIsNone(early['sources']['fr']['visible_records'])
        self.assertIn('after cutoff',early['sources']['fr']['status'])

if __name__=='__main__':
    unittest.main()
