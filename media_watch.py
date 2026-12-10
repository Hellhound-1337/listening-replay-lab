"""M05 attended news-metadata review. Coverage, never sentiment or public opinion."""
import argparse
from collections import Counter
import csv
from datetime import datetime,timedelta,timezone
import hashlib
from html import escape,unescape
import http.client
import io
import json
from pathlib import Path
import sqlite3
import re
import socket
import unicodedata

import eia_rss
from urllib.parse import parse_qs,parse_qsl,urlencode,urlsplit,urlunsplit

SCHEMA='m05-media-watch-v1'
SNAP='m05-gdelt-metadata-snapshot-v1'
MAX=32_768
MAX_REMOTE=256_000
MAX_ROWS=160
GDELT='api.gdeltproject.org'
DOCS='https://blog.gdeltproject.org/gdelt-doc-2-0-api-debuts/'
HEADER=('observed_at','retrieved_at','title','url')
NOTICE='Coverage in this bounded sample, not public opinion, sentiment, reliable statistical change, or feed uptime. No article text was fetched.'
DEMO=Path(__file__).resolve().parent/'fixtures'/'forge-media.csv'


def require(ok,msg):
    if not ok:raise ValueError(msg)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def canonical(v):
    return json.dumps(v,sort_keys=True,separators=(',',':'),allow_nan=False,ensure_ascii=True).encode()


def time(raw):
    require(isinstance(raw,str) and re.fullmatch('[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z',raw),'Use UTC as YYYY-MM-DDTHH:MM:SSZ.')
    return datetime.fromisoformat(raw[:-1]+'+00:00')


def stamp(dt):
    return dt.strftime('%Y-%m-%dT%H:%M:%SZ')


def json_body(raw):
    def pairs(items):
        a={}
        for k,v in items:
            require(k not in a,'Repeated metadata key.')
            a[k]=v
        return a
    return json.loads(raw,object_pairs_hook=pairs,parse_constant=lambda _:require(False,'Nonfinite values are unsupported.'))


def normalized_url(url):
    require(isinstance(url,str) and len(url)<=1400 and all(ord(c)>32 and ord(c)!=127 for c in url),'Invalid article address.')
    u=urlsplit(url);host=u.hostname
    require(u.scheme in ('http','https') and isinstance(host,str) and re.fullmatch(r'[a-z0-9-]+(?:\.[a-z0-9-]+)+',host)
            and not re.fullmatch(r'[0-9.]+',host) and not (u.username or u.password or u.port)
            and not host.endswith(('.local','.lan','.internal','.localhost'))
            and '\\' not in url,'Use ordinary public-web article links without ports or credentials.')
    query=[(k,v) for k,v in parse_qsl(u.query,keep_blank_values=True,max_num_fields=20)
           if not (k.casefold().startswith('utm_') or k.casefold() in ('fbclid','gclid'))]
    path=u.path or '/'
    # Identity retains semantic query values erased only for export/optional clicking.
    key=urlunsplit(('',host,path,urlencode(sorted(query)),''))
    safe_link=urlunsplit((u.scheme,host,path,'','')) if not query else None
    return host,key,safe_link


def item(observed,received,title,url):
    o,r=time(observed),time(received)
    require(o<=r,'An observed date cannot be later than its retrieval.')
    require(isinstance(title,str) and 3<=len(title)<=300 and title.isprintable(),'Use 3–300 printable characters for an article title.')
    title=unescape(title)
    require(title.isprintable(),'The title has unsupported controls.')
    host,key,link=normalized_url(url)
    return {'observed':o,'received':r,'title':title,'host':host,'key':key,'link':link}


def load(raw,kind):
    require(0<len(raw)<=MAX,'Metadata must be a nonempty file no larger than 32 KiB.')
    if kind in ('demo','csv','fictional-csv'):
        reader=csv.reader(io.StringIO(raw.decode('utf-8-sig'),newline=''),strict=True)
        require(tuple(next(reader,()))==HEADER,'Use the exact metadata CSV header.')
        rows=[]
        for row in reader:
            require(len(row)==4 and len(rows)<MAX_ROWS,'Metadata accepts at most 160 four-column rows.')
            rows.append(item(*row))
        return rows,{'type':('Original fictional metadata' if kind=='demo' else
                             'Fictional CSV rehearsal; not actual publisher coverage' if kind=='fictional-csv' else
                             'Operator-authorized metadata CSV; provenance not independently authenticated')}
    if kind=='eia':
        record=eia_rss.validated(raw)
        received=record['fetched_at']
        # The provider-specific allowlist proves this single semantic id
        # query is a public EIA article reference, not an arbitrary URL.
        rows=[dict(item(o,received,title,url),link=eia_rss.link(url)) for o,title,url in record['records']]
        return rows,{'type':eia_rss.PROVIDER+' · cached agency headlines, not live monitoring',
            'fetched_at':received,'raw_response_sha256':record['raw_sha256'],'docs':eia_rss.DOCS,
            'rights':eia_rss.RIGHTS,'publisher_times':'RSS publication dates, distinct from first retrieval',
            'earliest_retained_publication':min(r[0] for r in record['records']),
            'latest_retained_publication':max(r[0] for r in record['records']),
            'feed_items':record['input_items'],'skipped_items':record['skipped']}
    require(kind=='gdelt','Choose a supported input path.')
    packet=json_body(raw)
    require(isinstance(packet,dict) and set(packet)=={'schema','provider','fetched_at','query','raw_sha256','records','payload_sha256','row_count','skipped_rows'}
            and packet['schema']==SNAP and packet['provider']=='GDELT DOC 2.0 document index','Unsupported GDELT snapshot form.')
    payload={k:v for k,v in packet.items() if k!='payload_sha256'}
    require(sha(canonical(payload))==packet['payload_sha256'],'Snapshot failed its integrity check.')
    require(isinstance(packet['raw_sha256'],str) and re.fullmatch('[0-9a-f]{64}',packet['raw_sha256']),'Invalid response hash.')
    date=packet['fetched_at'];time(date)
    rows=packet['records']
    require(isinstance(rows,list) and len(rows)<=30 and all(isinstance(x,list) and len(x)==3 for x in rows),'Malformed bounded GDELT metadata.')
    return [item(o,date,title,url) for o,title,url in rows],{'type':'GDELT DOC article index replay, saved snapshot; not live',
               'fetched_at':date,'raw_response_sha256':packet['raw_sha256'],'docs':DOCS}


def query_terms(v):
    require(isinstance(v,str) and len(v)<=70 and all(ch.isprintable() for ch in v),'Use a short printable topic phrase.')
    return ' '.join(v.casefold().split())


def id_title(v):
    key=' '.join(re.findall(r'[^\W_]+',unicodedata.normalize('NFKC',v).casefold()))
    return key if len(key)>=28 and len(key.split())>=5 else None


def analyze(rows,provenance,settings,raw):
    first,last,a=(time(settings[x]) for x in ('start','end','as_of'))
    require(first<last<=a and last-first<=timedelta(days=14),'Use an ordered interval up to 14 days, ending no later than as-of.')
    topic=query_terms(settings['topic']);host=settings['source'].strip().lower()
    require(not host or re.fullmatch(r'[a-z0-9-]+(?:\.[a-z0-9-]+)+',host),'Filter by an exact publisher hostname.')
    seen=[r for r in rows if first<=r['observed']<last and (not host or r['host']==host)]
    visible=sorted((r for r in seen if r['received']<=a),
                    key=lambda r:(r['observed'],r['received'],r['key'],r['title']))
    by_url={}
    for r in visible:by_url.setdefault(r["key"],[]).append(r)
    conflict_keys={key for key,titles in by_url.items()
                   if len({query_terms_title(r["title"]) for r in titles})>1}
    def matches(r):
        return not topic or topic in query_terms_title(r["title"])
    eligible=[r for r in visible if matches(r)]
    withheld_keys={r["key"] for r in eligible if topic and r["key"] in conflict_keys}
    saved={}; duplicates=conflicts=0
    for r in eligible:
        key=r["key"]
        if key in withheld_keys:continue
        if key in saved:
            duplicates+=1
            conflicts+=query_terms_title(saved[key]['title'])!=query_terms_title(r['title'])
        else:saved[key]=r
    # Cautious heuristic: exact normalized headline, on the same UTC day, spanning >=2 hosts.
    groups={}
    for r in saved.values():
        k=id_title(r['title'])
        if k and r["key"] not in conflict_keys:groups.setdefault((r['observed'].date(),k),[]).append(r)
    syndicated={}
    for g in groups.values():
        if len({r['host'] for r in g})>=2:
            for r in g:syndicated[r['key']]=g

    sources={}
    for r in saved.values():
        h=r['host']; acc=sources.setdefault(h,{'records':0,'possible_syndication_records':0,'latest_observed':r['observed'],'latest_retrieval':r['received']})
        acc['records']+=1
        acc['possible_syndication_records']+=r['key'] in syndicated
        acc['latest_observed']=max(acc['latest_observed'],r['observed'])
        acc['latest_retrieval']=max(acc['latest_retrieval'],r['received'])
    for s in sources.values():
        age=int((a-s['latest_retrieval']).total_seconds())
        s['metadata_age_seconds']=age
        s['freshness']='stale-sample' if age>86400 else 'within-sample-age-limit'
        for k in ('latest_observed','latest_retrieval'):s[k]=stamp(s[k])
    day=Counter(r['observed'].date().isoformat() for r in saved.values())
    group_count=len({id(x) for x in syndicated.values()})
    report={'schema':SCHEMA,'settings':settings,'source_provenance':provenance,'input_sha256':sha(raw),'limits':NOTICE,
            'counts':{'visible_topic_rows':len(eligible),'after_as_of_receipts':sum(r['received']>a for r in seen),'unique_article_urls':len(saved),
                      'duplicate_url_rows':duplicates,'duplicate_url_changed_title_rows':conflicts,
                      'possible_syndication_groups':group_count,'unique_story_estimate':len(saved)-len(syndicated)+group_count},
            'identity_diagnostics':{'conflicting_urls_in_visible_source_window':len(conflict_keys),
                                    'matching_urls_withheld_for_conflicting_titles':len(withheld_keys),
                                    'scope':'Conflicts use deliveries from the selected publication/source window visible by the cutoff, before any title filter. Conflicting URLs never support a syndication match.'},
            'domains':dict(sorted(sources.items())),'observed_dates':dict(sorted(day.items()))}
    return report,[dict(row,group=len(syndicated.get(row['key'],[]))) for row in saved.values()]


def query_terms_title(v):
    return ' '.join(unicodedata.normalize('NFKC',v).casefold().split())


def refresh(q):
    require(re.fullmatch(r'[A-Za-z][A-Za-z-]{2,30}( [A-Za-z][A-Za-z-]{2,30}){1,3}',q) and len(q)<=70,
            'Use 2–4 simple public topic words, not people, internal phrases, or search operators.')
    path='/api/v2/doc/doc?'+urlencode({'query':'"'+q+'"','mode':'artlist','maxrecords':20,'timespan':'1week','sort':'datedesc','format':'json'})
    c=http.client.HTTPSConnection(GDELT,timeout=12)
    try:
        c.request('GET',path,headers={'Accept':'application/json','User-Agent':'M05 private single metadata query'})
        r=c.getresponse()
        require(r.status==200,f'GDELT metadata refresh returned HTTP {r.status}; no retry, redirect or fallback.')
        raw=r.read(MAX_REMOTE+1)
        require(len(raw)<=MAX_REMOTE,'Provider response is too large.')
    finally:c.close()
    got=stamp(datetime.now(timezone.utc))
    p=json_body(raw)
    require(isinstance(p,dict) and isinstance(p.get('articles'),list) and len(p['articles'])<=20,'GDELT did not provide the bounded article-list response.')
    rows=[]; skipped=0
    for a in p['articles']:
        try:
            if not isinstance(a,dict):raise ValueError()
            t=stamp(datetime.strptime(a.get('seendate',''),'%Y%m%dT%H%M%SZ').replace(tzinfo=timezone.utc))
            original=a.get('url');title=a.get('title')
            row=item(t,got,title,original)
            # Keep only validated returned links with no semantic query. No images or body requests.
            require(row['link'] and row['link'].startswith(('http://','https://')),'Sensitive/invalid link in returned metadata.')
            rows.append([t,title,row['link']])
        except (TypeError,ValueError):skipped+=1
    require(not p['articles'] or rows,'All returned rows refused metadata validation.')
    snapshot={'schema':SNAP,'provider':'GDELT DOC 2.0 document index','fetched_at':got,'query':q,'raw_sha256':sha(raw),
              'records':rows,'row_count':len(p['articles']),'skipped_rows':skipped}
    snapshot['payload_sha256']=sha(canonical(snapshot))
    return snapshot


def layout(title,content):
    return f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>M05 · Coverage workspace</title>
<style>body{{font:16px/1.55 system-ui;color:#172c41;background:#edf3f8;max-width:76rem;padding:1rem;margin:auto}}header,section{{background:white;padding:1rem 1.2rem;border:1px solid #d5e2ee;border-radius:12px;margin-bottom:1rem}}
label{{display:block;font-weight:650}}textarea{{width:100%;box-sizing:border-box}}input,select,textarea,button{{font:inherit}}.controls{{display:flex;gap:1rem;flex-wrap:wrap}}:focus-visible{{outline:3px solid #954719}}table{{border-collapse:collapse;width:100%}}th,td{{padding:.5rem;border-bottom:1px solid #d5e2ee;text-align:left}}.table{{overflow:auto}}code,p,li{{overflow-wrap:anywhere}}input,select,textarea{{max-width:100%}}a{{color:#145988}}</style></head><body><main><header><nav aria-label="Workspace"><a href="/">Original replay</a> · <a href="/metadata">Media coverage</a> · <a href="/metadata/compare">Compare two samples</a> · <a href="/metadata/institutions">Compare official institutional feeds</a></nav><h1>{title}</h1></header>{content}</main></body></html>'''


def form(error='',cache=None,notice=''):
    state=cache.state() if cache is not None else None
    feed_option=''
    feed_settings=''
    begin,end,asof,topic='2026-10-01T00:00:00Z','2026-10-04T00:00:00Z','2026-10-04T12:00:00Z','library'
    if state:
        mode='Last known-good EIA snapshot'
        if state['blob']:
            record=eia_rss.validated(state['blob'])
            times=[time(x[0]) for x in record['records']]
            asof=record['fetched_at'] if getattr(cache,'read_only',False) else stamp(max(time(record['fetched_at']),eia_rss.utcnow()))
            upper=min(max(times)+timedelta(seconds=1),time(asof))
            begin,end=stamp(max(min(times),upper-timedelta(days=14))),stamp(upper)
            if begin>=end:
                begin=stamp(upper-timedelta(seconds=1))
            feed_option=f'<option value="eia" selected>{mode}</option>'
            topic=''
        attempt=escape(state['last_attempt'] or 'Never')
        success=escape(state['last_success'] or 'None')
        status=escape(state['status'])
        note=f'<p role="status">{escape(notice)}</p>' if notice else ''
        refresh=('<p><strong>Offline archive replay.</strong> Refresh is disabled; the default information cutoff is the original retrieval.</p>'
                 if getattr(cache,'read_only',False) else '<p>Manual only, no background polling or redirects. One-hour interval between attempts. A failure keeps the last validated metadata available offline.</p><form action="/metadata/eia-refresh" method="post"><label><input type="checkbox" name="attest" value="authorized" required> Request the documented public feed now</label><button>Refresh EIA headlines</button></form>')
        pin=getattr(cache,'replay_sha256',None)
        pin_note=(f'<p>Exact local cache SHA-256 matched: <code>{escape(pin)}</code>. This is not a signature.</p>' if pin else
                  '<p>Session captures the validated local packet at launch; no independently supplied cache fingerprint was checked.</p>' if getattr(cache,'read_only',False) else '')
        feed_settings=f"""<section><h2>Official energy publishing feed</h2>{note}
<p>Source: <a href="{eia_rss.DOCS}">U.S. EIA Today in Energy RSS</a> · <a href="{eia_rss.RIGHTS}">Reuse terms</a>.
Last attempt: <strong>{attempt}</strong>; last successful validation: <strong>{success}</strong>; status: {status}.</p>
<p>This is a bounded agency publishing sample, not social posts, sentiment or representative coverage.</p>{refresh}{pin_note}</section>"""
    else:
        feed_settings='<section><p>EIA review can be opted in at launch with <code>--eia-cache</code> pointing at an approved private directory.</p></section>'
    alert=f'<p role="alert">{escape(error)}</p>' if error else ''
    return layout('Media coverage workspace',feed_settings+f'''<section>{alert}<p>{NOTICE}</p>
<form action="/metadata" method="post"><label for="kind">Input type</label><select name="kind" id="kind">
{feed_option}<option value="demo">Original fictional feed</option><option value="csv">Authorized metadata CSV</option><option value="fictional-csv">Fictional CSV rehearsal (no real coverage)</option><option value="gdelt">Saved GDELT metadata snapshot</option></select>
<label for="input">Paste a local export or saved snapshot (up to 32 KiB)</label><textarea id="input" name="input" rows="6" maxlength="{MAX}"></textarea>
<p>CSV header: <code>{','.join(HEADER)}</code>. Use authorized public article metadata only; no credentials, private targets or full text. Observation time is not necessarily publication time.</p>
<div class="controls"><div><label for="start">Start UTC, inclusive</label><input name="start" id="start" value="{begin}" required maxlength="20"></div>
<div><label for="end">End UTC, exclusive</label><input name="end" id="end" value="{end}" required maxlength="20"></div>
<div><label for="as_of">Information cutoff UTC</label><input name="as_of" id="as_of" value="{asof}" required maxlength="20"></div></div>
<div class="controls"><div><label for="topic">Title filter (optional)</label><input name="topic" id="topic" maxlength="70" value="{topic}"></div>
<div><label for="source">Exact publisher host (optional)</label><input name="source" id="source" maxlength="100"></div></div>
<p><label><input type="checkbox" name="attest" value="authorized" required> This is the demo or authorized and non-confidential metadata.</label></p>
<button name="output" value="html">Review coverage</button> <button name="output" value="json">Export aggregate audit</button></form>
<p>No pasted input is stored. Export omits titles and article links. A live EIA refresh is available only in the attended cache mode, never in offline replay. GDELT is never an automatic fallback.</p></section>''')


def table(label,head,rows):
    return f'<div class="table" tabindex="0" aria-label="{escape(label)}"><table><caption>{escape(label)}</caption><thead><tr>'+''.join(
        f'<th scope="col">{escape(h)}</th>' for h in head)+'</tr></thead><tbody>'+rows+'</tbody></table></div>'


def render(report,articles):
    e=lambda x:escape(str(x),quote=True)
    row=lambda *items:'<tr>'+''.join(f'<td>{e(x)}</td>' for x in items)+'</tr>'
    counts=report['counts']; data=report['source_provenance']
    provenance=''
    if data.get('publisher_times'):
        lo,hi=data['earliest_retained_publication'],data['latest_retained_publication']
        provenance=f"""<p>{e(data['publisher_times'])}. Feed metadata originally retrieved {e(data['fetched_at'])};
{e(data['feed_items'])} returned items and {e(data['skipped_items'])} skipped at normalization.
The returned publication dates range from {e(lo)} through {e(hi)}.
A zero is only zero matching headlines in this retained sample, not proof that the agency published nothing that day.
No dates inside or outside this span are claimed complete.
<a href="{eia_rss.DOCS}">EIA RSS attribution</a>. <a href="{eia_rss.RIGHTS}">Reuse terms</a>.
Raw response SHA-256: <code>{e(data['raw_response_sha256'])}</code>.</p>"""
    dates=''.join(row(k,v) for k,v in report['observed_dates'].items())
    domains=''.join(row(host,x['records'],x['possible_syndication_records'],x['latest_observed'],x['latest_retrieval'],x['freshness'])
                    for host,x in report['domains'].items())
    ls=''
    for article in articles[:60]:
        title=e(article['title'])
        if article['link'] and report['source_provenance']['type'] not in ('Original fictional metadata','Fictional CSV rehearsal; not actual publisher coverage'):
            title=f'<a href="{e(article["link"])}" rel="noreferrer noopener">{title}</a>'
        ls+=f'<li>{title}<br><small>{e(article["host"])} · {e(stamp(article["observed"]))}'+(
            f' · Possible syndication with {article["group"]} URLs.' if article['group'] else '')+'</small></li>'
    identity=report.get("identity_diagnostics",{})
    flags=(f'<p><strong>URL identity check:</strong> {identity["conflicting_urls_in_visible_source_window"]} URLs had conflicting titles in the visible source window; '
           f'{identity["matching_urls_withheld_for_conflicting_titles"]} matching URLs withheld from topic counts. '
           'Unfiltered URL inventory can show one representative per URL, but conflicting URLs do not qualify for cross-publisher grouping.</p>') if identity else ""
    return layout('Observed coverage review',f'''<section><h2>Summary</h2><p>{e(data['type'])}. {e(report['limits'])}</p>{provenance}{flags}
<p>{counts['visible_topic_rows']} visible matching rows before URL checks · {counts['unique_article_urls']} unique URLs · {counts['unique_story_estimate']} candidate stories after heuristic grouping · {counts['duplicate_url_rows']} duplicate URL deliveries · {counts['after_as_of_receipts']} late receipts.</p>
<p>Cross-publisher same-day matching groups {counts['possible_syndication_groups']} exact normalized headlines. This is not authorship verification or semantic clustering. Article freshness uses newest included retrieval; older than 24 hours is a stale <em>sample</em>, not a feed outage. No day/source totals are imputed for absent data.</p></section>
<section><h2>Time and source</h2>{table('Observed UTC date counts',['UTC date','Unique URLs'],dates or row('No matches','Not inferred'))}
{table('Publisher evidence',['Publisher','URLs','Possible syndication URLs','Latest observed','Latest retrieved','Sample freshness'],domains or row('No matching publishers','—','—','—','—','—'))}</section>
<section><h2>Article evidence</h2><p>Links open publisher pages only when clicked. At most 60 articles shown.</p><ol>{ls or '<li>No matching headline records.</li>'}</ol>
<p>Input SHA-256: <code>{e(report["input_sha256"])}</code>. The aggregate export contains no headline or URLs.</p></section>''')


def serve(h):
    cache=getattr(h.server,'eia',None)
    keys={'kind','input','start','end','as_of','topic','source','attest','output'}
    if h.headers.get_content_type()!='application/x-www-form-urlencoded' or h.headers.get('Transfer-Encoding') or h.headers.get('Content-Encoding'):
        h.reply(415,form('Use the bounded local metadata form.'));return
    lengths=h.headers.get_all('Content-Length')
    if lengths is None or len(lengths)!=1 or not re.fullmatch('[0-9]{1,8}',lengths[0]):
        h.reply(400,form('Invalid form size.'));return
    wire=int(lengths[0])
    if wire>3*MAX+2048:h.reply(413,form('Metadata form exceeds the size cap.'));return
    try:
        raw=h.rfile.read(wire)
        require(len(raw)==wire,'Incomplete form.')
        read=parse_qs(raw.decode('ascii'),keep_blank_values=True,strict_parsing=True,max_num_fields=len(keys),errors='strict')
        require(set(read)==keys and all(len(v)==1 for v in read.values()),'Use the listed form controls.')
        p={k:v[0] for k,v in read.items()}; mode=p['kind']
        require(mode in ('demo','csv','fictional-csv','gdelt','eia') and p['attest']=='authorized' and p['output'] in ('html','json'),'Choose authorized metadata and one output format.')
        require(mode not in ('demo','eia') or not p['input'],'Choose the CSV or snapshot type for pasted metadata.')
        if mode=='eia':
            require(cache is not None,'EIA opt-in cache has not been enabled.')
            blob=cache.state()['blob']
            require(blob is not None,'There is no verified cached EIA snapshot.')
        else:
            blob=DEMO.read_bytes() if mode=='demo' else p['input'].encode()
        rows,prov=load(blob,mode)
        if mode=='eia' and getattr(cache,'replay_sha256',None):
            prov['exact_local_cache_sha256']=cache.replay_sha256
        settings={k:p[k] for k in ('start','end','as_of','topic','source')}
        data,articles=analyze(rows,prov,settings,blob)
        h.reply(200,canonical(data)+b'\n' if p['output']=='json' else render(data,articles),'M05-coverage-aggregate.json' if p['output']=='json' else False)
    except (ValueError,csv.Error,UnicodeError,RecursionError,TypeError):
        h.reply(422,form('Invalid bounded metadata, controls, timestamps or snapshot integrity. Check the required format.',cache))
    except (socket.timeout,OSError,sqlite3.Error):
        h.reply(503,form('Could not complete local metadata review.'))


def serve_eia_refresh(h):
    cache=getattr(h.server,'eia',None)
    if not cache:
        h.reply(404,form('EIA cache is disabled.'));return
    if getattr(cache,'read_only',False):
        h.reply(403,form('EIA refresh is disabled in offline replay.',cache));return
    lengths=h.headers.get_all('Content-Length') or []
    if (h.headers.get_content_type()!='application/x-www-form-urlencoded' or h.headers.get('Transfer-Encoding')
        or h.headers.get('Content-Encoding') or len(lengths)!=1 or not re.fullmatch('[0-9]{1,3}',lengths[0])):
        h.reply(415,form('Use the explicit public-feed refresh form.',cache));return
    try:
        size=int(lengths[0])
        raw=h.rfile.read(size)
        require(len(raw)==size and raw==b'attest=authorized','Confirm the single public feed request.')
        note=cache.refresh()
        h.reply(200,form(cache=cache,notice=note))
    except (ValueError,OSError,UnicodeError,sqlite3.Error):
        h.reply(422,form('Invalid refresh request or cache state. No alternate source was used.'))


def cli_refresh(argv):
    p=argparse.ArgumentParser(prog='m05.py metadata-refresh',description='One attended GDELT metadata request; no article fetch.')
    p.add_argument('public_topic')
    p.add_argument('--output',type=Path,required=True)
    a=p.parse_args(argv)
    try:
        require(not a.output.exists() and not a.output.is_symlink(),'Select a new private snapshot file.')
        packet=refresh(a.public_topic)
        raw=canonical(packet)+b'\n'
        load(raw,'gdelt')
        with a.output.open('xb') as f:f.write(raw)
    except (OSError,ValueError,TypeError,UnicodeError,http.client.HTTPException) as err:
        p.exit(2,f'Refresh did not save data: {err}\n')
