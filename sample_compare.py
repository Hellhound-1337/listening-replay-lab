"""Compare separately retained, attended metadata samples; no network use."""
from collections import Counter
import csv
import socket
import sqlite3
from html import escape
from urllib.parse import parse_qs
import media_watch as m

OPTIONS=(('csv','Authorized metadata CSV'),('gdelt','Saved GDELT snapshot'),
         ('eia','Opted-in last-good EIA snapshot'),('demo','Fictional original sample'),
         ('fictional-csv','Separate fictional CSV rehearsal'))
LIMIT='Sample comparison, not a census, audience estimate, sentiment or evidence of unobserved coverage.'

def independent(rows, settings):
    start,end,cutoff=(m.time(settings[k]) for k in ('start','end','as_of'))
    m.require(start<end<=cutoff and (end-start).total_seconds()<=14*86400,'Use an ordered, bounded review interval.')
    candidate=[r for r in rows if start<=r['observed']<end and r['received']<=cutoff]
    refs={}
    for r in candidate:refs.setdefault(r['key'],[]).append(r)
    conflicts={key for key, group in refs.items() if len({m.query_terms_title(x['title']) for x in group})>1}
    selected={}
    for key,group in refs.items():
        if key not in conflicts:
            selected[key]=max(group,key=lambda record:record['received'])
    return selected,conflicts

def compare(left,right,settings):
    loaded=[]
    for blob,kind in (left,right):
        rows,prov=m.load(blob,kind)
        selected,conflict=independent(rows,settings)
        loaded.append((selected,conflict,prov, m.sha(blob),kind))
    l,lc,lp,lh,lk=loaded[0]; r,rc,rp,rh,rk=loaded[1]
    m.require((lh,lk)!=(rh,rk) and lh!=rh,'Supply two different source receipts, not the same bytes twice.')
    mixed=(lk in ('demo','fictional-csv'))!=(rk in ('demo','fictional-csv'))
    raw_common=set(l)&set(r)
    changed={key for key in raw_common if m.query_terms_title(l[key]['title'])!=m.query_terms_title(r[key]['title'])}
    withheld=set(lc)|set(rc)|changed
    topic=m.query_terms(settings['topic'])
    def selected(records,excluded):
        return {key:obj for key,obj in records.items() if key not in excluded
                and (not topic or topic in m.query_terms_title(obj['title']))}
    li=selected(l,set(lc) if mixed else withheld)
    ri=selected(r,set(rc) if mixed else withheld)
    def side(selected,prov,digest,conflicts):
        t=m.time(settings['as_of'])
        age=None if not selected else int((t-max(x['received'] for x in selected.values())).total_seconds())
        return {'source':prov['type'],'source_retrieved_at':prov.get('fetched_at'),'input_sha256':digest,
            'strict_unique_urls':len(selected),'intrasample_conflicting_urls':len(conflicts),
            'publisher_counts':dict(sorted(Counter(x['host'] for x in selected.values()).items())),
            'receipt_age_seconds':age,'sample_status':'no matching evidence' if age is None else 'stale sample' if age>86400 else 'not stale by 24h rule'}
    same=set(li)&set(ri); union=set(li)|set(ri)
    return {'schema':'m05.source-comparison-v1','settings':settings,'limits':LIMIT,
            'mixed_fictional_real_rehearsal':mixed,'left':side(li,lp,lh,lc),'right':side(ri,rp,rh,rc),
            'cross_sample_title_conflict_count':None if mixed else len(changed),
            'union_ambiguous_url_count':None if mixed else len(withheld),'dedup_scope':'Exact canonical URLs and normalized titles only; date semantics can differ across samples.',
            'common_stable_urls':None if mixed else len(same),
            'left_only':None if mixed else len(set(li)-set(ri)),
            'right_only':None if mixed else len(set(ri)-set(li)),
            'retained_union':None if mixed else len(union)}

def form(error='',report=None):
    result=''
    if report:
        def line(i):
            r=report[i]
            return f"<tr><th scope='row'>{i.title()}</th><td>{escape(r['source'])}</td><td>{r['strict_unique_urls']}</td><td>{escape(r['sample_status'])}</td></tr>"
        summary=(f"<p>Stable shared URLs: {report['common_stable_urls']} · left-only: {report['left_only']} · right-only: {report['right_only']}.</p>"
                 if not report['mixed_fictional_real_rehearsal'] else '<p>Rehearsal mixes fictional and other material; shared and exclusive tallies are deliberately unavailable.</p>')
        withheld='' if report['mixed_fictional_real_rehearsal'] else f"{report['union_ambiguous_url_count']} URL identities withheld across both. "
        result='<section><h2>Comparison result</h2>'+m.table('Independent inventories',('Input','Evidence type','Stable URLs retained','Sample status'),line('left')+line('right'))+summary+f"<p>{withheld}Stale does not mean an outage.</p></section>"
    fields=''
    for i in ('left','right'):
        options=''.join(f'<option value="{key}">{label}</option>' for key,label in OPTIONS)
        fields+=f'<fieldset><legend>{i.title()} sample</legend><label for="{i}_kind">Evidence type</label><select name="{i}_kind" id="{i}_kind">{options}</select><label for="{i}_data">Paste authorized metadata</label><textarea maxlength="{m.MAX}" rows="4" name="{i}_data" id="{i}_data"></textarea></fieldset>'
    alert=f'<p role="alert">{escape(error)}</p>' if error else ''
    controls=''.join(f'<label for="{name}">{label}</label><input name="{name}" id="{name}" value="{value}" required maxlength="20"> ' for name,label,value in
          [('start','UTC start inclusive','2026-10-01T00:00:00Z'),('end','UTC end exclusive','2026-10-04T00:00:00Z'),('as_of','UTC receipt cutoff','2026-10-04T12:00:00Z')])
    return m.layout('Compare retained media samples',result+f'''<section>{alert}<p>{LIMIT} Select a shared time window and cutoff; the input clocks can reflect different data collection events.</p>
<form action="/metadata/compare" method="post">{fields}{controls}<label for="topic">Literal title phrase (optional)</label><input id="topic" name="topic" maxlength="70">
<label><input type="checkbox" name="attest" value="authorized" required> These are approved public metadata or expressly fictional samples.</label>
<button name="output" value="html">Review two samples</button> <button name="output" value="json">Export bounded comparison</button>
</form><p>Uses existing local receipts, not a provider request. CSV format: <code>{','.join(m.HEADER)}</code>. Export has no article titles, direct links or raw per-article rows.</p></section>''')

def serve(h):
    if h.headers.get_content_type()!='application/x-www-form-urlencoded' or h.headers.get('Transfer-Encoding') or h.headers.get('Content-Encoding'):
        return h.reply(415,form('Use the local comparison form.'))
    sizes=h.headers.get_all('Content-Length') or []
    if len(sizes)!=1 or not sizes[0].isascii() or not sizes[0].isdigit() or len(sizes[0])>6:
        return h.reply(400,form('Use one bounded form body.'))
    n=int(sizes[0])
    if n>6*m.MAX+4096:return h.reply(413,form('Two samples must each fit in 32 KiB.'))
    keys={'left_kind','left_data','right_kind','right_data','start','end','as_of','topic','attest','output'}
    try:
        data=h.rfile.read(n)
        m.require(len(data)==n,'Incomplete form.')
        raw=parse_qs(data.decode('ascii'),keep_blank_values=True,max_num_fields=len(keys),strict_parsing=True,errors='strict')
        m.require(set(raw)==keys and all(len(x)==1 for x in raw.values()),'Use each listed control once.')
        p={k:v[0] for k,v in raw.items()}
        m.require(p['attest']=='authorized' and p['output'] in ('html','json'),'Confirm authorized source metadata.')
        samples=[]
        for i in ('left','right'):
            blob,kind=p[i+'_data'].encode(),p[i+'_kind']
            m.require(kind in dict(OPTIONS),'Unknown source type.')
            if kind in ('demo','eia'):
                m.require(not blob,'Choose an explicit import type for pasted data.')
                if kind=='demo':blob=m.DEMO.read_bytes()
                else:
                    cache=getattr(h.server,'eia',None)
                    m.require(cache is not None,'Start with an opted-in EIA cache.')
                    blob=cache.state()['blob']
                    m.require(blob is not None,'No approved last-good EIA snapshot.')
            samples.append((blob,kind))
        report=compare(*samples,{k:p[k] for k in ('start','end','as_of','topic')})
        return h.reply(200,m.canonical(report)+b'\n','M05-media-comparison.json') if p['output']=='json' else h.reply(200,form(report=report))
    except (ValueError,TypeError,csv.Error,UnicodeError,RecursionError):
        return h.reply(422,form('Two different permitted samples and a valid shared date window are required.'))
    except (OSError,socket.timeout,sqlite3.Error):
        return h.reply(503,form('The local comparison was unavailable. No source was refreshed or replaced.'))
