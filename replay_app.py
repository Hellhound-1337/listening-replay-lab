"""M05 offline replay session. Standard library only; no collection or storage."""
import argparse, collections, hashlib, html, json, re, socket
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs
import m05
import media_watch
import institutional_compare
import federal_register
import sample_compare
import eia_rss
import sqlite3

ROOT=Path(__file__).resolve().parent
SCENARIOS={"demo":("Original fictional case","replay.json"),"late":("Late deliveries and contradictions","replay-late.json"),"import":("Paste a synthetic JSON fixture",None)}
DEFAULT_START="2034-04-01T12:20:00Z"
DEFAULT_END="2034-04-01T12:22:00Z"
MAX_FORM=m05.MAX_BYTES*3+2048
MAX_STEPS=24
CSP="default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'"
escape=lambda s:html.escape(str(s),quote=True)
canon=lambda v:json.dumps(v,sort_keys=True,separators=(",",":"),ensure_ascii=True,allow_nan=False).encode("ascii")

def load(data):
    if not 0<len(data)<=m05.MAX_BYTES:
        raise ValueError("Replay JSON must be between 1 byte and 512 KiB.")
    def pairs(entries):
        d={}
        for k,v in entries:
            if k in d: raise ValueError("Duplicate JSON key.")
            d[k]=v
        return d
    def constant(_): raise ValueError("Non-finite JSON values are not supported.")
    try:
        raw=json.loads(data.decode("utf-8"),object_pairs_hook=pairs,parse_constant=constant)
        checked=m05.verify(raw)
    except (TypeError,ValueError,RecursionError):
        raise ValueError("Invalid synthetic replay JSON. Use the documented posts and heartbeats shape.") from None
    return raw,checked

def timestamps(start,end,step):
    if not re.fullmatch(r"[1-9]|[1-5][0-9]|60",step):
        raise ValueError("Step must be a whole number from 1 to 60 minutes.")
    try:
        a,b=m05.instant(start),m05.instant(end)
    except (ValueError,TypeError):
        raise ValueError("Enter real UTC dates with seconds 00: YYYY-MM-DDTHH:MM:00Z.") from None
    if a.second or b.second or not 1970<=a.year<=b.year<=2099 or b<a:
        raise ValueError("Use ordered minute-aligned UTC dates from 1970 through 2099.")
    stride=int(step)
    minutes=(b-a)//m05.M
    if minutes%stride or minutes//stride>=MAX_STEPS:
        raise ValueError("The step must reach the end exactly, with no more than 24 snapshots.")
    return [a+i*stride*m05.M for i in range(minutes//stride+1)]

def diag(checked,t):
    out={}
    for src in m05.SOURCES:
        d=collections.Counter()
        health=collections.defaultdict(set)
        for kind in ("posts","heartbeats"):
            for row,e,r in checked[kind]:
                if row["source"]!=src:continue
                win=m05.window(e,t)
                if not win:continue
                if r>t:d[(win,kind,"pending")]+=1
                elif r>e:d[(win,kind,"late_visible")]+=1
                if kind=="heartbeats" and r<=t:health[(win,e)].add(row["state"])
        for (win,_),statuses in health.items():
            if statuses=={"ok","down"}:d[(win,"heartbeats","conflict_slots")]+=1
        out[src]={win:{"pending_post_rows":d[(win,"posts","pending")],
                       "late_visible_post_rows":d[(win,"posts","late_visible")],
                       "pending_heartbeat_rows":d[(win,"heartbeats","pending")],
                       "late_visible_heartbeat_rows":d[(win,"heartbeats","late_visible")],
                       "contradictory_heartbeat_slots":d[(win,"heartbeats","conflict_slots")]}
                  for win in ("current","prior")}
    return out

def session(mode,data,start,end,step):
    times=timestamps(start,end,step)
    raw,checked=load(data)
    snaps=[]
    for t in times:
        stamp=t.strftime("%Y-%m-%dT%H:%M:%SZ")
        replay=m05.replay(raw,stamp)
        snaps.append({"replay":replay,"receipt_timing_by_source":diag(checked,t)})
    payload={"schema":"m05-offline-session-v1","source_kind":mode,"input_sha256":hashlib.sha256(data).hexdigest(),
        "settings":{"start_utc":start,"end_utc":end,"step_minutes":int(step),"snapshots":len(snaps)},
        "interpretation":"Synthetic replay only. Late and pending counts are raw-row diagnostics in the event window, not accepted post counts. Conflicting IDs are quarantined; heartbeat conflicts count as down. Age uses the window end. No notifications or collection.",
        "snapshots":snaps}
    return {**payload,"canonical_payload_sha256":hashlib.sha256(canon(payload)).hexdigest()}

def page(result=None,error=None):
    selected=result["source_kind"] if result else "late"
    settings=result["settings"] if result else {}
    start=escape(settings.get("start_utc",DEFAULT_START))
    end=escape(settings.get("end_utc",DEFAULT_END))
    step=settings.get("step_minutes",1)
    options="".join(f'<option value="{k}"{" selected" if k==selected else ""}>{escape(v[0])}</option>' for k,v in SCENARIOS.items())
    msg=f'<p role="alert">{escape(error)}</p>' if error else ""
    top=f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>M05 offline replay session</title>
<style>body{{font:16px/1.55 system-ui;color:#172033;margin:1.5rem auto;padding:0 1rem;max-width:72rem}}label{{display:block;font-weight:bold;margin-top:.5rem}}input,textarea,button,select{{font:inherit}}textarea{{width:100%;box-sizing:border-box}}:focus-visible{{outline:3px solid #1d4ed8}}code{{overflow-wrap:anywhere}}.scroll{{overflow:auto}}td,th{{padding:.4rem;text-align:left;white-space:nowrap;border-bottom:1px solid #bbb}}caption{{text-align:left;font-weight:bold}}</style>
</head><body><main><h1>M05 · Offline listening replay</h1><p><strong>Synthetic only. Nothing is collected or sent.</strong></p><p><a href="/metadata">Open permitted media coverage workspace</a> · <a href="/metadata/compare">Compare retained media samples</a></p>{msg}
<form action="/session" method="post">
<label for="source">Scenario</label><select name="source" id="source">{options}</select>
<label for="fixture">Synthetic fixture JSON (only for Paste)</label><textarea name="fixture" id="fixture" maxlength="524288" rows="4" aria-describedby="fixture-help"></textarea><p id="fixture-help">Paste validated posts and heartbeats JSON, up to 512 KiB. Do not paste any real user data.</p>
<label for="start">Start UTC minute</label><input name="start" id="start" maxlength="20" value="{start}" required aria-describedby="time-help">
<label for="end">End UTC minute</label><input name="end" id="end" maxlength="20" value="{end}" required aria-describedby="time-help">
<label for="step">Step (minutes)</label><input name="step" id="step" type="number" min="1" max="60" value="{step}" required aria-describedby="time-help"><p id="time-help">Example: {DEFAULT_START}. Set start equal to end for one snapshot. Up to 24 inclusive snapshots; step must reach end exactly.</p>
<button name="output" value="html">Replay selected timeline</button> <button name="output" value="json">Download audit JSON</button>
</form>"""
    if result:
        if selected=="import":
            top+='<p>The app has not kept the imported fixture. To download this same timeline, paste the same JSON again with the same settings.</p>'
        top=top+'<h2>Selected replay session</h2><p>Input SHA-256: <code>'+escape(result["input_sha256"])+'</code></p><p>'+escape(result["interpretation"])+'</p>'
        heads=("Source","Window","Posts","Healthy / down / missing","Last healthy age (min)","Coverage","Late posts","Pending posts","Late heartbeats","Pending heartbeats","Heartbeat conflict slots")
        for snap in result["snapshots"]:
            r=snap["replay"]
            rows=[]
            for src in r["source_reports"]:
                for w,win in src["windows"].items():
                    d=snap["receipt_timing_by_source"][src["source"]][w]
                    age=win["minutes_since_latest_ok_in_window"]
                    cols=(w,win["posts"],f"{win['heartbeats_ok']} / {win['heartbeats_down']} / {win['heartbeats_missing']}",
                        "none" if age is None else age,win["coverage"])
                    cols+=tuple(d[k] for k in ("late_visible_post_rows","pending_post_rows","late_visible_heartbeat_rows","pending_heartbeat_rows","contradictory_heartbeat_slots"))
                    rows.append("<tr><th scope='row'>"+escape(src["source"])+"</th>"+"".join("<td>"+escape(x)+"</td>" for x in cols)+"</tr>")
            stamp=escape(r["as_of_utc"])
            sigs="; ".join(f"{x['source']} {x['topic']}: {x['prior']} to {x['current']}" for x in r["replay_signals"]) or "none"
            statuses="; ".join(f"{s['source']}: {s['signal_status'].replace('_',' ')}" for s in r["source_reports"])
            ex=r["exclusions"]
            top+=f'<h3>{stamp}</h3><p>Replay signals: {escape(sigs)}. {escape(statuses)}.</p><p>Pending post rows overall: {ex["not_yet_visible_post_rows"]}; exact duplicate deliveries: {ex["exact_duplicate_rows"]}; conflicting post IDs quarantined: {ex["conflicting_post_ids_quarantined"]}.</p>'
            top+=f'<div class="scroll" role="region" tabindex="0" aria-label="Source health at {stamp}"><table><caption>Source health at {stamp}</caption><thead><tr>'+''.join('<th scope="col">'+escape(h)+'</th>' for h in heads)+'</tr></thead><tbody>'+''.join(rows)+'</tbody></table></div>'
        top+='<p>Audit payload SHA-256: <code>'+escape(result["canonical_payload_sha256"])+'</code></p>'
    return top+"</main></body></html>"

class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup();self.request.settimeout(4)
    def log_message(self,*_):pass
    def reply(self,status,body,filename=False):
        if isinstance(body,str):body=body.encode()
        self.send_response(status);self.send_header("Content-Type","application/json; charset=utf-8" if filename else "text/html; charset=utf-8")
        self.send_header("Cache-Control","no-store");self.send_header("Content-Security-Policy",CSP)
        self.send_header("Referrer-Policy","same-origin");self.send_header("X-Content-Type-Options","nosniff")
        if filename:self.send_header("Content-Disposition",'attachment; filename="'+(filename if isinstance(filename,str) else 'M05-offline-replay.json')+'"')
        self.send_header("Content-Length",str(len(body)));self.end_headers();self.wfile.write(body)
    def host(self):return f"127.0.0.1:{self.server.server_port}"
    def trusted(self):
        if self.headers.get_all("Host")!=[self.host()]:
            self.reply(403,page(error="Use the exact loopback address."));return False
        return True
    def do_GET(self):
        if not self.trusted():return
        if self.path==institutional_compare.ROUTE:
            institutional_compare.serve(self);return
        if self.path=="/metadata/compare":
            self.reply(200,sample_compare.form());return
        if self.path=="/metadata":
            try:self.reply(200,media_watch.form(cache=getattr(self.server,"eia",None)))
            except (ValueError,OSError,sqlite3.Error):self.reply(422,media_watch.form("Could not open the EIA cache."))
            return
        self.reply(200 if self.path=="/" else 404,page(error=None if self.path=="/" else "Page not found."))
    def do_POST(self):
        if not self.trusted():return
        if self.headers.get_all("Origin")!=["http://"+self.host()] or self.headers.get("Sec-Fetch-Site")=="cross-site":
            self.reply(403,page(error="Use the local form."));return
        if self.path==institutional_compare.ROUTE:
            institutional_compare.serve(self);return
        if self.path=="/metadata/compare":
            sample_compare.serve(self);return
        if self.path=="/metadata":
            media_watch.serve(self);return
        if self.path=="/metadata/eia-refresh":
            media_watch.serve_eia_refresh(self);return
        if self.path!="/session":
            self.reply(404,page(error="Page not found."));return
        if self.headers.get_content_type()!="application/x-www-form-urlencoded" or self.headers.get("Transfer-Encoding") or self.headers.get("Content-Encoding"):
            self.reply(415,page(error="Use the local form."));return
        n=self.headers.get_all("Content-Length")
        if n is None or len(n)!=1 or not re.fullmatch(r"[0-9]{1,8}",n[0]):
            self.reply(400,page(error="Invalid form size."));return
        size=int(n[0])
        if size>MAX_FORM:
            self.reply(413,page(error="Form too large."));return
        try:
            blob=self.rfile.read(size)
            if len(blob)!=size:raise ValueError("Incomplete form.")
            try:
                values=parse_qs(blob.decode("ascii"),keep_blank_values=True,max_num_fields=6,strict_parsing=True,errors="strict")
            except (UnicodeError,ValueError):
                raise ValueError("Could not parse the bounded local replay form.") from None
            if set(values)!={"source","fixture","start","end","step","output"} or any(len(v)!=1 for v in values.values()):
                raise ValueError("Missing or repeated form control.")
            fields={k:v[0] for k,v in values.items()}
            mode,fmt=fields["source"],fields["output"]
            if mode not in SCENARIOS or fmt not in ("html","json") or (mode!="import" and fields["fixture"]):
                raise ValueError("Choose a listed scenario, or Paste to use supplied JSON.")
            if mode=="import":data=fields["fixture"].encode("utf-8")
            else:
                with (ROOT/"fixtures"/SCENARIOS[mode][1]).open("rb") as f:data=f.read(m05.MAX_BYTES+1)
            out=session(mode,data,fields["start"],fields["end"],fields["step"])
        except (UnicodeError,ValueError) as e:
            message=str(e) if type(e) is ValueError else "Use UTF-8 text."
            self.reply(422,page(error=message));return
        except (socket.timeout,OSError):
            self.reply(503,page(error="Could not complete the local replay."));return
        self.reply(200,canon(out)+b"\n" if fmt=="json" else page(out),fmt=="json")

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--port",type=int,default=8769)
    eia=p.add_mutually_exclusive_group()
    eia.add_argument("--eia-cache",type=Path,help="Enable attended official EIA feed in an existing private directory")
    eia.add_argument("--eia-replay-dir",type=Path,help="Replay existing verified EIA cache read-only; refresh is disabled")
    p.add_argument("--eia-replay-sha256",help="Exact lowercase SHA-256 from a separately trusted offline cache receipt")
    p.add_argument("--fr-replay",type=Path,help="Use a private retained Federal Register projection without external refresh")
    p.add_argument("--fr-replay-sha256",help="Exact SHA-256 of the authorized Federal Register projection")
    a=p.parse_args()
    if bool(a.fr_replay)!=bool(a.fr_replay_sha256):p.error("Supply both Federal Register packet and exact pin.")
    if a.eia_replay_sha256 is not None and not a.eia_replay_dir:p.error("Cache pin requires --eia-replay-dir")
    if not 0<=a.port<=65535:p.error("port out of range")
    try:
        with HTTPServer(("127.0.0.1",a.port),Handler) as server:
            server.eia=(eia_rss.Cache(a.eia_replay_dir,read_only=True,replay_sha256=a.eia_replay_sha256) if a.eia_replay_dir else
                        eia_rss.Cache(a.eia_cache) if a.eia_cache else None)
            server.fr=federal_register.read_receipt(a.fr_replay,a.fr_replay_sha256) if a.fr_replay else None
            print(f"http://127.0.0.1:{server.server_port}/",flush=True)
            try:server.serve_forever()
            except KeyboardInterrupt:pass
    except (OSError,ValueError,sqlite3.Error):p.exit(1,"Could not start the app or open the opted-in bounded institutional archives.\n")
if __name__=="__main__":main()
