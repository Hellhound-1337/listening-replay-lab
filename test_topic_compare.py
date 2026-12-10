import hashlib
import json
import pathlib
import subprocess
import sys
import unittest

import replay_app as app
import topic_compare as tc


class ComparisonCLI(unittest.TestCase):
    def cli(self, *args):
        return subprocess.run([sys.executable, "-B", str(app.ROOT/"topic_compare.py"), *args],
                              capture_output=True, timeout=5)

    def test_first_minute_oracle_and_trace(self):
        proc = self.cli("--format", "json")
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout, self.cli("--format", "json").stdout)
        r = json.loads(proc.stdout)
        digest = r.pop("canonical_payload_sha256")
        self.assertEqual(digest, hashlib.sha256(app.canon(r)).hexdigest())
        self.assertEqual(r["matched_sources"], ["fixture-forum"])
        self.assertEqual(r["notification_actions"], 0)
        self.assertEqual([(q["prior"]["share"], q["current"]["share"], q["share_delta"])
                          for q in r["comparisons"]], [("1/3", "3/4", "5/12"), ("1/3", "1/8", "-5/24")])
        posts = json.loads((app.ROOT/r["fixture"]).read_bytes())["posts"]
        for q in r["comparisons"]:
            for label, n in [("prior", 3), ("current", 8)]:
                w = q[label]
                refs = w["denominator_post_rows_1_based"]
                self.assertEqual(len(set(refs)), n)
                self.assertTrue(set(w["topic_post_rows_1_based"]) <= set(refs))
                self.assertTrue(all(posts[i-1]["source"] == "fixture-forum" for i in refs))
        pricing = json.loads(self.cli("--topic", "pricing", "--topic", "quality", "--format", "json").stdout)
        self.assertEqual(pricing["comparisons"][0]["current"]["topic_posts"], 0)

    def test_degraded_is_not_zero(self):
        args = ("--as-of", "2034-04-01T12:22:00Z")
        proc = self.cli(*args, "--format", "json")
        self.assertEqual(proc.returncode, 0)
        r = json.loads(proc.stdout)
        self.assertEqual(r["matched_sources"], [])
        self.assertEqual(r["receipt_timing_by_source"]["fixture-forum"]["current"]["contradictory_heartbeat_slots"], 1)
        self.assertEqual(sum(e["kind"]=="conflicting_id" for e in r["trace_exclusions"]), 2)
        self.assertIsNone(r["comparisons"][0]["current"]["all_eligible_posts"])
        self.assertIsNone(r["comparisons"][0]["share_delta"])
        self.assertIn(b"comparison unavailable", self.cli(*args).stdout)

    def test_invalid_then_valid(self):
        for args in [("--topic", "quality", "--topic", "quality"),
                     ("--as-of", "2034-04-01T12:23:00Z"), ("--scenario", "import")]:
            r = self.cli(*args)
            self.assertEqual((r.returncode, r.stdout), (2, b""))
        self.assertEqual(self.cli("--scenario", "demo").returncode, 0)
