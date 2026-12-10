from contextlib import closing
from datetime import datetime,timedelta,timezone
import http.client
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from urllib.parse import urlencode

import eia_rss as e
import media_watch as w
import replay_app

START=datetime(2026,10,4,14,0,tzinfo=timezone.utc)
ONE="""<item><title>Energy report across three regions</title>
<link>https://www.eia.gov/todayinenergy/detail.php?id=12345</link>
<pubDate>Sat, 03 Oct 2026 13:00:00 GMT</pubDate><description>TEST_ONLY Never expose body</description>
<author>author-fixture@example.com</author></item>"""
SECOND=ONE.replace("12345","56789").replace("Energy report across three regions","Fuel storage monitor for analysts")
THIRD=ONE.replace("12345","12345").replace("Energy report across three regions","Energy report across three regions")
INVALID=ONE.replace("www.eia.gov","outside.invalid")
RAW=('<rss version="2.0"><channel>'+ONE+SECOND+THIRD+INVALID+'</channel></rss>').encode()


class FeedCore(unittest.TestCase):
    def test_schema_projection_and_canonical_link(self):
        packet=e.normalize(RAW,START)
        self.assertEqual(packet["input_items"],4)
        self.assertEqual(len(packet["records"]),3)
        self.assertEqual(packet["skipped"],1)
        blob=e.canonical(packet)
        self.assertNotIn(b"TEST_ONLY",blob)
        self.assertNotIn(b"author-fixture",blob)
        rows,provenance=w.load(blob,"eia")
        result,items=w.analyze(rows,provenance,dict(start="2026-10-03T00:00:00Z",
            end="2026-10-04T00:00:00Z",as_of=e.stamp(START),topic="energy",source="www.eia.gov"),blob)
        self.assertEqual(result["counts"]["unique_article_urls"],1)
        self.assertEqual(result["counts"]["duplicate_url_rows"],1)
        self.assertEqual(items[0]["link"],"https://www.eia.gov/todayinenergy/detail.php?id=12345")
        self.assertNotIn("Energy report",json.dumps(result))

    def test_invalid_xml_gate_and_date(self):
        for raw in (b'<?xml version="1.0"?><!DOCTYPE rss [<!ENTITY x "test">]><rss/>',
                    RAW.replace(b"GMT",b""),b"<rss version='1.0'/>"):
            with self.subTest(raw=raw[:32]),self.assertRaises(ValueError):
                e.normalize(raw,START)
        with self.assertRaises(ValueError):
            e.validated(e.canonical(e.normalize(RAW,START)).replace(b"Fuel storage monitor",b"Fake storage monitor"))

    def test_offline_recovery_conditional_and_attempt_cooldown(self):
        with TemporaryDirectory() as d:
            p=Path(d)
            cache=e.Cache(p)
            clock=[START]
            def now():return clock[0]
            calls=[]
            def f(headers):
                calls.append(headers)
                return 200,RAW,{"etag":'"test-abc"',"modified":"Sat, 03 Oct 2026 13:00:00 GMT"}
            cache.refresh(f,now)
            cached=cache.state()["blob"]
            self.assertIsNotNone(cached)
            self.assertEqual(e.Cache(p).state()["blob"],cached)
            cache.refresh(f,now)
            self.assertEqual(len(calls),1)
            clock[0]+=timedelta(hours=1)
            def unchanged(headers):
                self.assertEqual(headers,{"If-None-Match":'"test-abc"',"If-Modified-Since":"Sat, 03 Oct 2026 13:00:00 GMT"})
                return 304,b"",{}
            cache.refresh(unchanged,now)
            self.assertEqual(cache.state()["blob"],cached)
            self.assertEqual(cache.state()["last_success"],e.stamp(clock[0]))
            clock[0]+=timedelta(hours=1)
            def denied(headers):
                raise ValueError("EIA returned HTTP 429; no retry or redirect.")
            cache.refresh(denied,now)
            self.assertIn("last known-good unchanged",cache.state()["status"])
            self.assertEqual(cache.state()["blob"],cached)
            self.assertEqual(cache.state()["last_success"],e.stamp(clock[0]-timedelta(hours=1)))


class WorkspaceRoute(unittest.TestCase):
    def test_primary_replay_discovery_and_actual_local_export(self):
        with TemporaryDirectory() as d, replay_app.HTTPServer(("127.0.0.1",0),replay_app.Handler) as server:
            server.eia=e.Cache(Path(d))
            server.eia.refresh(lambda _:(200,RAW,{}),lambda:START)
            t=Thread(target=server.serve_forever,daemon=True)
            t.start()
            origin=f"http://127.0.0.1:{server.server_port}"
            def request(method,path,fields=None,then=origin):
                with closing(http.client.HTTPConnection("127.0.0.1",server.server_port,timeout=3)) as c:
                    kwargs={"headers":{"Content-Type":"application/x-www-form-urlencoded","Origin":then}} if method=="POST" else {}
                    c.request(method,path,urlencode(fields) if fields else None,**kwargs)
                    r=c.getresponse()
                    return r.status,dict(r.getheaders()),r.read().decode()
            try:
                self.assertIn("Open permitted media coverage workspace",request("GET","/")[2])
                self.assertIn("Last known-good EIA snapshot",request("GET","/metadata")[2])
                self.assertEqual(request("POST","/metadata/eia-refresh",{"attest":"authorized"},then="https://elsewhere.invalid")[0],403)
                params=dict(kind="eia",input="",start="2026-10-03T00:00:00Z",end="2026-10-04T00:00:00Z",
                        as_of=e.stamp(START),topic="energy",source="www.eia.gov",attest="authorized",output="html")
                status,_,body=request("POST","/metadata",params)
                self.assertEqual(status,200)
                self.assertIn("Publisher",body)
                self.assertIn("detail.php?id=12345",body)
                j=request("POST","/metadata",{**params,"output":"json"})
                self.assertEqual(j[0],200)
                self.assertIn("attachment",j[1]["Content-Disposition"])
                self.assertNotIn("detail.php",j[2])
                self.assertNotIn("TEST_ONLY",j[2])
                self.assertEqual(json.loads(j[2])["counts"]["unique_article_urls"],1)
            finally:
                server.shutdown()
                t.join(3)

    def test_read_only_replay_has_no_live_route_and_fixed_information_cutoff(self):
        with TemporaryDirectory() as d, replay_app.HTTPServer(("127.0.0.1",0),replay_app.Handler) as server:
            p=Path(d)
            with self.assertRaises(ValueError):
                e.Cache(p,read_only=True)
            self.assertFalse((p/e.DB).exists())
            writable=e.Cache(p)
            writable.refresh(lambda _:(200,RAW,{}),lambda:START)
            immutable=(p/e.DB).read_bytes()
            server.eia=e.Cache(p,read_only=True)
            t=Thread(target=server.serve_forever,daemon=True)
            t.start()
            try:
                with closing(http.client.HTTPConnection("127.0.0.1",server.server_port,timeout=3)) as c:
                    c.request("GET","/metadata")
                    res=c.getresponse()
                    html=res.read().decode()
                    self.assertIn("Offline archive replay",html)
                    self.assertIn(f'name="as_of" id="as_of" value="{e.stamp(START)}"',html)
                    self.assertNotIn("Refresh EIA headlines",html)
                    c.request("POST","/metadata/eia-refresh","attest=authorized",
                              {"Content-Type":"application/x-www-form-urlencoded","Origin":f"http://127.0.0.1:{server.server_port}"})
                    denied=c.getresponse()
                    self.assertEqual(denied.status,403)
                    self.assertIn("disabled in offline replay",denied.read().decode())
                def forbidden(_):
                    self.fail("Offline replay called refresh")
                with self.assertRaises(ValueError):
                    server.eia.refresh(forbidden,lambda:START)
                self.assertEqual((p/e.DB).read_bytes(),immutable)
            finally:
                server.shutdown()
                t.join(3)

    def test_pinned_replay_refuses_changed_file_and_freezes_selection(self):
        import sqlite3
        with TemporaryDirectory() as d:
            directory=Path(d)
            writable=e.Cache(directory)
            writable.refresh(lambda _:(200,RAW,{}),lambda:START)
            path=directory/e.DB
            initial=path.read_bytes()
            frozen=e.Cache(directory,read_only=True,replay_sha256=e.digest(initial))
            unpinned=e.Cache(directory,read_only=True)
            packet=frozen.state()["blob"]
            changed=e.validated(packet)
            changed["records"][0][1]="Fictional substitute title"
            changed["payload_sha256"]=e.digest(e.canonical({k:v for k,v in changed.items() if k!="payload_sha256"}))
            with closing(sqlite3.connect(path)) as db,db:
                db.execute("UPDATE recent SET blob=?",(e.canonical(changed),))
            self.assertEqual(frozen.state()["blob"],packet)
            self.assertEqual(unpinned.state()["blob"],packet)
            with self.assertRaisesRegex(ValueError,"fingerprint"):
                e.Cache(directory,read_only=True,replay_sha256=e.digest(initial))
            self.assertEqual(e.Cache(directory,read_only=True,replay_sha256=e.digest(path.read_bytes())).state()["blob"],
                             e.canonical(changed))
            self.assertIn("Exact local cache SHA-256 matched",w.form(cache=frozen))

    def test_no_match_not_publisher_zero_claim(self):
        blob=e.canonical(e.normalize(RAW,START))
        rows,prov=w.load(blob,'eia')
        actual,articles=w.analyze(rows,prov,{"start":"2026-10-01T00:00:00Z","end":"2026-10-02T00:00:00Z",
             "as_of":e.stamp(START),"topic":"","source":""},blob)
        self.assertEqual(actual["counts"]["unique_article_urls"],0)
        self.assertIn("No dates inside or outside this span are claimed complete",w.render(actual,articles))
        self.assertEqual(actual["source_provenance"]["latest_retained_publication"],"2026-10-03T13:00:00Z")
