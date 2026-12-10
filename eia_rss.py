"""Allowlisted, attended metadata capture from EIA's official Today in Energy RSS."""
from contextlib import closing
from datetime import datetime,timedelta,timezone
from email.utils import parsedate_to_datetime
from hashlib import sha256
import http.client
import json
import os
import re
import sqlite3
from urllib.parse import urlsplit
from xml.etree import ElementTree as ET

HOST="www.eia.gov"
PATH="/rss/todayinenergy.xml"
DOCS="https://www.eia.gov/tools/rssfeeds/"
RIGHTS="https://www.eia.gov/about/copyrights_reuse.php"
PROVIDER="U.S. Energy Information Administration · Today in Energy RSS"
SCHEMA="m05-official-eia-rss-metadata-v1"
MAX_RAW=256_000
MAX_RECORDS=60
MAX_PACKET=32_768
DB="m05-eia-last-good.sqlite3"
COOLDOWN=timedelta(hours=1)
MIMES={"application/rss+xml","application/xml","text/xml"}


def utcnow():
    return datetime.now(timezone.utc).replace(microsecond=0)


def stamp(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def timestamp(s):
    return datetime.strptime(s,"%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def canonical(obj):
    return json.dumps(obj,sort_keys=True,separators=(",",":"),ensure_ascii=True,allow_nan=False).encode()


def digest(raw):
    return sha256(raw).hexdigest()


def require(v,message):
    if not v:
        raise ValueError(message)


def link(u):
    p=urlsplit(u)
    require(p.scheme=="https" and p.netloc==HOST and p.path=="/todayinenergy/detail.php" and
            re.fullmatch(r"id=[0-9]{1,10}",p.query) and not p.fragment,
            "Unexpected EIA article reference.")
    return u


def normalize(raw,fetched):
    require(0<len(raw)<=MAX_RAW,"RSS response exceeds the byte cap.")
    text=raw.decode("utf-8-sig")
    require(not re.search(r"<!\s*(?:DOCTYPE|ENTITY)",text,re.I),"Unsupported XML declarations.")
    try:
        root=ET.fromstring(text)
    except ET.ParseError:
        raise ValueError("Malformed RSS feed.") from None
    require(root.tag=="rss" and root.attrib.get("version")=="2.0","Expected RSS 2.0.")
    channel=root.find("channel")
    require(channel is not None,"RSS channel is missing.")
    rss=channel.findall("item")
    require(1<=len(rss)<=MAX_RECORDS,"Feed is empty or exceeds the item cap.")
    accepted=[]
    bad=0
    for x in rss:
        try:
            require(all(len(x.findall(tag))==1 for tag in ("title","link","pubDate")),"Incomplete RSS item.")
            title=x.findtext("title").strip()
            url=link(x.findtext("link").strip())
            published=parsedate_to_datetime(x.findtext("pubDate"))
            require(published.tzinfo is not None,"Missing publisher timezone.")
            t=published.astimezone(timezone.utc)
            require(3<=len(title)<=300 and title.isprintable() and t<=fetched,"Invalid title or publication date.")
            # Ignore all publisher description, author, imagery and content tags.
            accepted.append([stamp(t),title,url])
        except (AttributeError,TypeError,ValueError,OverflowError):
            bad+=1
    require(bool(accepted),"No validated publisher metadata items.")
    payload={"schema":SCHEMA,"provider":PROVIDER,"endpoint":"https://"+HOST+PATH,
             "fetched_at":stamp(fetched),"raw_sha256":digest(raw),"input_items":len(rss),"skipped":bad,
             "records":accepted}
    return {**payload,"payload_sha256":digest(canonical(payload))}


def validated(blob):
    require(0<len(blob)<=MAX_PACKET,"Packet exceeds the replay byte cap.")
    packet=json.loads(blob)
    require(isinstance(packet,dict) and set(packet)=={"schema","provider","endpoint","fetched_at","raw_sha256","input_items",
          "skipped","records","payload_sha256"} and
          packet["schema"]==SCHEMA and packet["provider"]==PROVIDER and packet["endpoint"]=="https://"+HOST+PATH,
          "Unexpected EIA metadata schema.")
    payload={k:v for k,v in packet.items() if k!="payload_sha256"}
    require(digest(canonical(payload))==packet["payload_sha256"] and
            isinstance(packet["raw_sha256"],str) and re.fullmatch(r"[a-f0-9]{64}",packet["raw_sha256"]),
            "EIA snapshot failed checksum validation.")
    rows=packet["records"]
    require(isinstance(rows,list) and type(packet["input_items"]) is int and type(packet["skipped"]) is int and
            1<=len(rows)<=MAX_RECORDS and len(rows)+packet["skipped"]==packet["input_items"]<=MAX_RECORDS
            and packet["skipped"]>=0,"Malformed bounded RSS rows.")
    received=timestamp(packet["fetched_at"])
    for row in rows:
        require(isinstance(row,list) and len(row)==3,"Malformed RSS metadata row.")
        o,title,u=row
        require(all(isinstance(x,str) for x in row) and 3<=len(title)<=300 and title.isprintable() and
                timestamp(o)<=received and bool(link(u)),"Invalid cached RSS metadata.")
    return packet


def validator(v):
    return v if isinstance(v,str) and len(v)<=250 and v.isascii() and all(32<=ord(c)<127 for c in v) else ""


def get(headers):
    c=http.client.HTTPSConnection(HOST,timeout=8)
    try:
        c.request("GET",PATH,headers={"Accept":"application/rss+xml, application/xml, text/xml",
                "User-Agent":"M05-attended-eia-metadata/0.2",**headers})
        reply=c.getresponse()
        if reply.status==304:
            return 304,b"",{}
        require(reply.status==200,f"EIA returned HTTP {reply.status}; no retry or redirect.")
        require(reply.getheader("Content-Type","").split(";",1)[0].strip().lower() in MIMES,
                "EIA did not return a recognized RSS/XML content type.")
        return 200,reply.read(MAX_RAW+1),{
            "etag":validator(reply.getheader("ETag")),"modified":validator(reply.getheader("Last-Modified"))}
    finally:
        c.close()


class Cache:
    def __init__(self,folder,*,read_only=False,replay_sha256=None):
        self.read_only=read_only
        self.replay_sha256=replay_sha256
        self._frozen=None
        self._pinned_bytes=None
        require(replay_sha256 is None or (self.read_only and re.fullmatch(r"[a-f0-9]{64}",replay_sha256)),
                "An exact cache SHA-256 pin is only available for offline replay.")
        require(folder.is_dir() and not folder.is_symlink(),"Choose an approved existing local cache directory.")
        self.path=folder.resolve()/DB
        if not self.path.exists():
            require(not self.read_only,"No saved verified EIA archive was found.")
            fd=os.open(self.path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
            os.close(fd)
            with closing(self._open()) as db,db:
                db.execute("""CREATE TABLE recent (only_one INT PRIMARY KEY CHECK(only_one=1),
                   blob BLOB, checked TEXT, successful TEXT, status TEXT, etag TEXT, modified TEXT)""")
                db.execute("INSERT INTO recent VALUES(1,NULL,'','','not-requested','','')")
                db.execute("PRAGMA user_version=1")
        if self.replay_sha256:
            require(not self.path.is_symlink() and self.path.is_file(),"Invalid bounded RSS cache file.")
            with self.path.open("rb") as f:
                self._pinned_bytes=f.read(1024*1024+1)
            require(len(self._pinned_bytes)<=1024*1024 and digest(self._pinned_bytes)==self.replay_sha256,
                    "Local EIA cache does not match the exact replay fingerprint.")
        with closing(self._open()) as db:
            require(db.execute("PRAGMA user_version").fetchone()[0]==1
                    and db.execute("SELECT COUNT(*) FROM recent").fetchone()[0]==1,
                    "Invalid or unsupported local RSS cache.")
        if self.read_only:
            self._frozen=self.state()
            require(self._frozen["blob"] is not None,"No saved verified EIA archive was found.")
            self._pinned_bytes=None

    def _open(self):
        if self._pinned_bytes is not None:
            require(hasattr(sqlite3.Connection,"deserialize"),"Exact offline replay requires SQLite deserialize support.")
            db=sqlite3.connect(":memory:")
            try:
                db.deserialize(self._pinned_bytes)
                db.execute("PRAGMA trusted_schema=OFF")
                db.execute("PRAGMA query_only=ON")
            except BaseException:
                db.close()
                raise
            return db
        require(not self.path.is_symlink() and self.path.is_file() and self.path.stat().st_size<=1024*1024,
                "Invalid bounded RSS cache file.")
        db=(sqlite3.connect(self.path.as_uri()+"?mode=ro",uri=True,timeout=2) if self.read_only
            else sqlite3.connect(self.path,timeout=2))
        db.execute("PRAGMA trusted_schema=OFF")
        return db

    def state(self):
        if self._frozen is not None:
            return self._frozen.copy()
        with closing(self._open()) as db:
            blob,c,s,status,e,m=db.execute("SELECT blob,checked,successful,status,etag,modified FROM recent").fetchone()
        if blob:
            validated(blob)
        return {"blob":blob,"last_attempt":c,"last_success":s,"status":status,"etag":e,"modified":m}

    def refresh(self,fetch=get,clock=utcnow):
        require(not self.read_only,"EIA refresh is disabled in offline replay.")
        pre=self.state()
        # Reserve attempt in its own transaction: concurrent app instances do
        # not race a rate limit and even a killed attempt is remembered.
        started=clock()
        with closing(self._open()) as db,db:
            db.execute("BEGIN IMMEDIATE")
            previous=db.execute("SELECT checked FROM recent WHERE only_one=1").fetchone()[0]
            if previous and started-timestamp(previous)<COOLDOWN:
                return "Manual EIA check skipped: wait at least one hour. Last known-good data remain available."
            db.execute("UPDATE recent SET checked=?,status=? WHERE only_one=1",(stamp(started),"attempted; not completed"))
        headers={}
        if pre["blob"]:
            if pre["etag"]:headers["If-None-Match"]=validator(pre["etag"])
            if pre["modified"]:headers["If-Modified-Since"]=validator(pre["modified"])
        try:
            status,raw,meta=fetch(headers)
            require(status in (200,304),"Unexpected RSS response state.")
            if status==304:
                require(pre["blob"],"A cache-validation response needs a previous snapshot.")
                packet=pre["blob"]
                event="Source confirmed unchanged; prior snapshot retained"
                tag,changed=pre["etag"],pre["modified"]
            else:
                packet=canonical(normalize(raw,clock()))
                validated(packet)
                event="Verified EIA metadata retrieved"
                tag,changed=validator(meta.get("etag")),validator(meta.get("modified"))
        except (ValueError,UnicodeError,OSError,http.client.HTTPException,TypeError) as exc:
            failed=str(exc) if type(exc) is ValueError and str(exc).startswith(("EIA returned HTTP","Feed is empty","No validated","Expected RSS","EIA did not return","Malformed RSS")) else "Response, network or validation failure."
            with closing(self._open()) as db,db:
                db.execute("UPDATE recent SET status=? WHERE only_one=1",("Refresh failed; last known-good unchanged. "+failed,))
            return "EIA refresh failed: "+failed+" No fallback; last known-good data (if any) are unchanged."
        with closing(self._open()) as db,db:
            db.execute("UPDATE recent SET blob=?,successful=?,status=?,etag=?,modified=? WHERE only_one=1",
                       (packet,stamp(clock()),event,tag,changed))
        return event+". Review the cached metadata below."
