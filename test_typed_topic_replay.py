import json
from pathlib import Path
import subprocess,sys,tempfile,unittest

R=Path(__file__).resolve().parent
F=R/"fixtures/typed-listening.json"


class TypedEntry(unittest.TestCase):
    def cli(self, fixture=F, fmt="json"):
        return subprocess.run([sys.executable,"-B","typed_topic_replay.py","--input",str(fixture),
            "--start","2037-05-11T12:20:00Z","--end","2037-05-11T12:22:00Z",
            "--topic","shipping","--topic","quality","--topic","pricing","--format",fmt],
            cwd=R,capture_output=True,timeout=5)

    def test_timeline_case_and_navigation(self):
        out=self.cli()
        self.assertEqual(out.returncode,0)
        self.assertEqual(out.stdout,self.cli().stdout)
        r=json.loads(out.stdout)
        a,b,c=r["snapshots"]
        self.assertEqual(a["matched_sources"],["fixture-forum"])
        self.assertEqual(a["comparisons"][0]["share_delta"],"1/3")   # 2/3 versus 1/3
        self.assertEqual(a["comparisons"][1]["current"]["topic_post_rows_1_based"],[6])
        self.assertEqual(b["comparisons"][1]["current"]["topic_posts"],0)
        self.assertEqual(b["comparisons"][2]["current"]["topic_post_rows_1_based"],[7])
        self.assertTrue(any(x["kind"]=="conflicting_id" and x["post_rows_1_based"]==[6,8] for x in b["trace_exclusions"]))
        self.assertEqual(c["matched_sources"],[])
        self.assertIsNone(c["comparisons"][0]["current"]["all_eligible_posts"])
        self.assertEqual(c["receipt_timing_by_source"]["fixture-forum"]["current"]["contradictory_heartbeat_slots"],1)
        page=self.cli(fmt="html").stdout
        self.assertIn(b'href="#t1-pricing"',page)
        self.assertIn(b'id="t1-pricing"',page)
        self.assertNotIn(b"https://",page)

    def test_invalid_field_and_recovery(self):
        with tempfile.TemporaryDirectory() as t:
            bad=Path(t)/"bad.json"
            obj=json.loads(F.read_text())
            obj["posts"][0]["text"]="DO_NOT_ECHO_MARKER"
            bad.write_text(json.dumps(obj))
            r=self.cli(bad)
            self.assertEqual((r.returncode,r.stdout),(2,b""))
            self.assertNotIn(b"DO_NOT_ECHO_MARKER",r.stderr)
            self.assertEqual(self.cli().returncode,0)
