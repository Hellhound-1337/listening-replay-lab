import copy,json,subprocess,sys,unittest
from pathlib import Path
import m05
ROOT=Path(__file__).resolve().parent
FIX=ROOT/'fixtures'/'replay.json'
DATA=json.loads(FIX.read_text())
ASOF='2034-04-01T12:20:00Z'
def replay(data=DATA,t=ASOF):return m05.replay(data,t)
class TestReplay(unittest.TestCase):
    def test_demo_totals_and_health(self):
        a,b=replay()['source_reports']
        self.assertEqual([a['windows'][x]['posts'] for x in ['current','prior']],[8,3])
        self.assertEqual([b['windows'][x]['posts'] for x in ['current','prior']],[6,1])
        now=b['windows']['current']
        self.assertEqual([now['heartbeats_ok'],now['heartbeats_down'],now['heartbeats_missing']],[3,4,3])
        self.assertEqual(now['minutes_since_latest_ok_in_window'],7)
    def test_signal_only_for_complete_source(self):
        r=replay()
        self.assertEqual(r['replay_signals'],[{'source':'fixture-forum','topic':'shipping','current':6,'prior':1,'status':'replay_signal_only'}])
        self.assertEqual(r['source_reports'][1]['signal_status'],'suppressed_incomplete_coverage')
        self.assertEqual(r['notification_actions'],0)
    def test_exclusions(self):
        self.assertEqual(replay()['exclusions'],{'not_yet_visible_post_rows':2,'exact_duplicate_rows':1,
                                                'conflicting_post_ids_quarantined':1})
    def test_source_scoped_duplicate_not_global(self):
        data=copy.deepcopy(DATA)
        data['posts']=[dict(source=s,id='ev-0001',event=ASOF,received=ASOF,text='Shipping good') for s in m05.SOURCES]
        r=replay(data)
        self.assertEqual(r['exclusions']['exact_duplicate_rows'],0)
        self.assertTrue(all(x['windows']['current']['posts']==1 for x in r['source_reports']))
    def test_window_edges(self):
        t=m05.instant(ASOF)
        self.assertEqual(m05.window(t,t),'current')
        self.assertEqual(m05.window(t-10*m05.M,t),'prior')
        self.assertIsNone(m05.window(t-20*m05.M,t))
        self.assertIsNone(m05.window(t+m05.M,t))
    def test_later_asof_does_not_use_same_visibility(self):
        self.assertEqual(replay(t='2034-04-01T12:21:00Z')['exclusions']['not_yet_visible_post_rows'],0)
    def test_unknown_and_mixed_are_explicit(self):
        cases=[('Good courier','shipping','positive'),('Great price, poor delivery','unknown','mixed'),
               ('Not great shipping','shipping','unknown'),('General conversation','unknown','unknown'),
               ('Poor quality','quality','negative'),('Quality looks good but broken','quality','mixed'),
               ('Discount available','pricing','unknown'),('No delivery is needed','shipping','unknown')]
        for text,topic,sentiment in cases:
            self.assertEqual(m05.classify(text),(topic,sentiment))
    def test_source_health_conflict_fails_closed(self):
        data=copy.deepcopy(DATA)
        data['heartbeats'].append({'source':'fixture-forum','event':ASOF,'received':ASOF,'state':'down'})
        r=replay(data)
        self.assertEqual(r['source_reports'][0]['windows']['current']['heartbeats_down'],1)
        self.assertFalse(r['replay_signals'])
    def test_source_with_nothing_not_marked_healthy(self):
        r=replay({'posts':[],'heartbeats':[]})
        self.assertTrue(all(x['windows']['current']['coverage']=='degraded' for x in r['source_reports']))
    def test_bad_time_and_source(self):
        with self.assertRaises(ValueError):replay(t='2034-04-01T12:20:01Z')
        data=copy.deepcopy(DATA);data['posts'][0]['source']='public-profile'
        with self.assertRaises(ValueError):replay(data)
    def test_report_omits_post_text_and_active_content(self):
        r=replay();h=m05.render(r)
        self.assertIn('SYNTHETIC REPLAY ONLY',h)
        for x in ('Tracking was helpful','<script','<form','https://'):
            self.assertNotIn(x,h+json.dumps(r))
    def test_cli_outputs_identical(self):
        for mode in ('json','html'):
            got=subprocess.check_output([sys.executable,str(ROOT/'m05.py'),str(FIX),'--format',mode])
            self.assertEqual(got,(ROOT/'demo'/f'report.{mode}').read_bytes())
if __name__=='__main__':unittest.main()
