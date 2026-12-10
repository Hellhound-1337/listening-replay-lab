import hashlib,http.client,json,os,pathlib,re,selectors,signal,subprocess,sys,time,unittest
from urllib.parse import urlencode
import replay_app as app
ROOT=pathlib.Path(__file__).resolve().parent

class Session(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        t=time.monotonic()
        p=cls.proc=subprocess.Popen([sys.executable,"replay_app.py","--port","0"],cwd=ROOT,
          env=dict(os.environ,PYTHONDONTWRITEBYTECODE="1"),stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        with selectors.DefaultSelector() as sel:
            sel.register(p.stdout,selectors.EVENT_READ)
            assert sel.select(3),"startup deadline"
            line=p.stdout.readline().strip()
        cls.port=int(re.fullmatch(r"http://127\.0\.0\.1:(\d+)/",line)[1])
        cls.startup_ms=round((time.monotonic()-t)*1000,2)
    @classmethod
    def tearDownClass(cls):
        cls.proc.send_signal(signal.SIGINT)
        o,e=cls.proc.communicate(timeout=4)
        assert cls.proc.returncode==0,(o,e)
    def http(self,fields=None):
        c=http.client.HTTPConnection("127.0.0.1",self.port,timeout=5)
        try:
            if fields is None:c.request("GET","/")
            else:c.request("POST","/session",urlencode(fields),{
                "Origin":f"http://127.0.0.1:{self.port}","Content-Type":"application/x-www-form-urlencoded"})
            r=c.getresponse();return r.status,dict(r.headers),r.read()
        finally:c.close()
    def req(self,**kw):
        return self.http({"source":"late","start":app.DEFAULT_START,"end":app.DEFAULT_END,"step":"1","fixture":"","output":"json",**kw})
    def test_late_visibility_quarantine_and_health(self):
        status,h,b=self.req()
        self.assertEqual(status,200)
        self.assertEqual(h["Content-Disposition"],'attachment; filename="M05-offline-replay.json"')
        self.assertEqual(h["Cache-Control"],"no-store")
        d=json.loads(b)
        ss=d["snapshots"]
        self.assertEqual([x["replay"]["as_of_utc"] for x in ss],["2034-04-01T12:20:00Z","2034-04-01T12:21:00Z","2034-04-01T12:22:00Z"])
        rs=[x["replay"] for x in ss]
        fw=[x["source_reports"][0]["windows"]["current"] for x in rs]
        self.assertEqual([x["posts"] for x in fw],[8,9,7])
        self.assertEqual([(x["heartbeats_ok"],x["heartbeats_down"],x["heartbeats_missing"],x["minutes_since_latest_ok_in_window"]) for x in fw],[(10,0,0,0),(9,0,1,1),(9,1,0,0)])
        self.assertEqual([x["exclusions"]["conflicting_post_ids_quarantined"] for x in rs],[1,1,2])
        self.assertEqual([len(x["replay_signals"]) for x in rs],[1,0,0])
        self.assertEqual([x["notification_actions"] for x in rs],[0,0,0])
        diag=[x["receipt_timing_by_source"]["fixture-forum"]["current"] for x in ss]
        self.assertEqual([x["pending_post_rows"] for x in diag],[2,1,0])
        self.assertEqual([x["late_visible_post_rows"] for x in diag],[1,2,3])
        self.assertEqual([x["pending_heartbeat_rows"] for x in diag],[1,2,0])
        self.assertEqual([x["late_visible_heartbeat_rows"] for x in diag],[0,0,2])
        self.assertEqual([x["contradictory_heartbeat_slots"] for x in diag],[0,0,1])
    def test_repeat_digest_and_legacy_baseline(self):
        first=self.req(source="demo",end=app.DEFAULT_START)[2]
        self.assertEqual(first,self.req(source="demo",end=app.DEFAULT_START)[2])
        d=json.loads(first);h=d.pop("canonical_payload_sha256")
        self.assertEqual(len(d["snapshots"]),1)
        self.assertEqual(hashlib.sha256(app.canon(d)).hexdigest(),h)
        self.assertEqual(d["snapshots"][0]["replay"],json.loads((ROOT/"demo/report.json").read_bytes()))
    def test_import_html_and_no_raw_payload(self):
        fixture=(ROOT/"fixtures/replay-late.json").read_text()
        for output in ("html","json"):
            s,h,b=self.req(source="import",fixture=fixture,output=output)
            self.assertEqual(s,200)
            self.assertNotIn(b"Late fictional contradiction",b)
            self.assertNotIn(b"ev-0046",b)
            if output=="html":
                self.assertIn(b"has not kept the imported fixture",b)
                self.assertIn(b"Replay signals:",b)
            else:self.assertEqual(json.loads(b)["input_sha256"],hashlib.sha256(fixture.encode()).hexdigest())
    def test_operator_time_controls_and_validation(self):
        self.assertEqual(self.http()[0],200)
        self.assertEqual(len(json.loads(self.req(step="2")[2])["snapshots"]),2)
        for args in ({"step":"3"},{"end":"2034-04-02T12:20:00Z"},{"start":"2034-04-01T12:20:01Z"},
          {"source":"import","fixture":'{"posts":[],"posts":[],"heartbeats":[]}'},{"source":"import","fixture":"[1]"},
          {"source":"import","fixture":" "*524289}):
            s,h,b=self.req(**args)
            self.assertEqual(s,422);self.assertNotIn("Content-Disposition",h);self.assertIn(b'role="alert"',b)
        self.assertEqual(self.req()[0],200)
if __name__=="__main__":unittest.main()
