"""Separate editorial and regulatory source comparisons on retained public metadata."""
from collections import Counter
from datetime import date,timedelta
from html import escape
import re, socket, sqlite3, unicodedata
from urllib.parse import parse_qs

import eia_rss as eia
import federal_register as fr
import media_watch as media

ROUTE='/metadata/institutions'
LABELS={'eia':'EIA · Today in Energy','fr':'Federal Register · Energy Department'}
SCOPES={'eia':'Editorial energy headlines. Rolling RSS retention; earlier coverage is unknown.',
        'fr':'Indexed Energy Department documents. Bounded newest results page, not assured complete coverage.'}


def words(s):
    return tuple(re.findall(r'[^\W_]+',unicodedata.normalize('NFKC',s).casefold(),re.UNICODE))


def hits(text,query):
    if not query:return True
    t=words(text)
    return any(t[i:i+len(query)]==query for i in range(len(t)-len(query)+1))


def report(eia_packet,fr_packet,start,end,as_of,topic,scope='both'):
    if scope not in ('both','eia','fr'):raise ValueError('Choose an institutional source.')
    fr.trial_endpoint(start,end)
    a=eia.timestamp(as_of)
    if date.fromisoformat(end)>a.date()+timedelta(days=1):
        raise ValueError('Do not select dates beyond the receipt cutoff.')
    if len(topic)>70 or (topic and not words(topic)):raise ValueError('Use a title phrase of 1–70 characters.')
    q=words(topic)
    present={}
    if eia_packet:
        stamp=eia_packet['fetched_at']
        rows=[(url,d[:10],title,url) for d,title,url in eia_packet['records'] if eia.timestamp(d)<=a]
        present['eia']=(stamp,eia_packet['payload_sha256'],eia_packet['input_items'],eia_packet['skipped'],
                        None,None,rows)
    if fr_packet:
        present['fr']=(fr_packet['receipt_time'],fr_packet['payload_sha256'],fr_packet['returned_rows'],
                       fr_packet['skipped_rows'],fr_packet['total_count'],fr_packet['total_pages'],fr_packet['records'])
    days=[(date.fromisoformat(start)+timedelta(days=n)).isoformat()
          for n in range((date.fromisoformat(end)-date.fromisoformat(start)).days)]
    results={}
    titles={}
    for key in ('eia','fr') if scope=='both' else (scope,):
        basis={'display':LABELS[key],'scope':SCOPES[key],'fresh_by_24h':None,'receipt_time':None,
               'visible_records':None,'matching_records':None,'daily':[],'receipt_age_seconds':None,
               'status':'no approved receipt loaded'}
        if key not in present:results[key]=basis;continue
        when,sha,total,skipped,eligible,pages,rows=present[key]
        if eia.timestamp(when)>a:
            results[key]=dict(basis,status='receipt arrived after cutoff; record counts withheld')
            continue
        unique={}; conflict=set()
        for ident,d,title,u in rows:
            if not start<=d<end:continue
            if ident not in unique:unique[ident]=(d,title,u)
            elif unique[ident][0]!=d or words(unique[ident][1])!=words(title):conflict.add(ident)
        all_visible={ident:r for ident,r in unique.items() if ident not in conflict}
        chosen=[r for r in all_visible.values() if hits(r[1],q)]
        retained_by_day=Counter(r[0] for r in all_visible.values())
        matched_by_day=Counter(r[0] for r in chosen)
        age=int((a-eia.timestamp(when)).total_seconds())
        daily=[{'date':d,'retained':retained_by_day[d] or None,'topic_matches':matched_by_day[d] if retained_by_day[d] else None} for d in days]
        results[key]=dict(basis,status='saved sample older than 24h' if age>86400 else 'saved sample within 24h',receipt_time=when,
                          receipt_age_seconds=age,fresh_by_24h=age<=86400,payload_sha256=sha,
                          returned_before_validation=total,skipped_in_capture=skipped,visible_records=len(all_visible),
                          matching_records=len(chosen),identity_conflicts=len(conflict),daily=daily,
                          query_total_reported_by_index=eligible,source_pages=pages,
                          candidate_dates_with_receipts=sum(x['retained'] is not None for x in daily),
                          missing_evidence_dates=sum(x['retained'] is None for x in daily))
        titles[key]=chosen
    return ({'schema':'m05.institutional-comparison.v1','inputs':{'start':start,'end_exclusive':end,'cutoff_utc':as_of,'topic':topic,'scope':scope},
        'sources':results,'merged_denominator':None,'sentiment':None,
        'date_semantics':'Compare publication calendar labels, not simultaneity. EIA publisher timestamps are UTC; Federal Register provides date only.',
        'limits':'Observed institutional metadata only. Different editorial and regulatory denominators never pooled. Missing evidence is not zero publisher output, outage, reach, public opinion or sentiment. Source freshness is receipt age, not event age.'},titles)


def start_fields(eia_packet,fr_packet):
    start,end=('2026-11-25','2026-12-09') if fr_packet is None else (fr_packet['start_date'],fr_packet['end_date_exclusive'])
    return {'start':start,'end':end,'as_of':max((p for p in (fr_packet and fr_packet['receipt_time'],eia_packet and eia_packet['fetched_at']) if p),
                                                default=eia.stamp(eia.utcnow())),'topic':'electricity','scope':'both'}


def page(fields,out=None,titles=None,error=None):
    e=lambda x:escape(str(x),quote=True)
    display="<p><a href='/metadata'>Back to the media coverage workspace</a></p>"
    if error:display+=f'<p role="alert" tabindex="-1" autofocus>{e(error)}</p>'
    display+='<section><p>Use two retained, read-only official institutional publishing samples. This page does not poll or refresh providers. For an explicit bounded Federal Register metadata acquisition, see the README.</p>'
    display+=f'''<form method="post" action="{ROUTE}">
<label for="institution-scope">Institutional sources</label><select name="scope" id="institution-scope">{''.join(f'<option value="{k}"'+(' selected' if k==fields['scope'] else '')+f'>{v}</option>' for k,v in [('both','Compare both'),*LABELS.items()])}</select>
<label for="institution-topic">Literal title phrase (optional)</label><input name="topic" id="institution-topic" value="{e(fields['topic'])}" maxlength="70">
<label for="institution-start">Publication day from</label><input type="date" name="start" id="institution-start" value="{e(fields['start'])}" required>
<label for="institution-end">Publication day before</label><input type="date" name="end" id="institution-end" value="{e(fields['end'])}" required>
<label for="institution-cutoff">Receipt cutoff (UTC)</label><input name="as_of" id="institution-cutoff" value="{e(fields['as_of'])}" maxlength="20" required>
<button name="output" value="html">Review institutional evidence</button> <button name="output" value="json">Download aggregate comparison JSON</button>
</form></section>'''
    if out:
        display+=f'<section><h2>Read the samples separately</h2><p>{e(out["limits"])}</p><p>{e(out["date_semantics"])}</p></section>'
        for key,row in out['sources'].items():
            display+=f'<section><h2>{e(row["display"])}</h2><p>{e(row["scope"])} <strong>{e(row["status"])}</strong>.</p>'
            if row['receipt_time'] is not None:
                display+=f'<p><strong>{row["matching_records"]} title matches / {row["visible_records"]} retained.</strong> {row["missing_evidence_dates"]} dates lack validated sample evidence. Source receipt: {e(row["receipt_time"])}.</p>'
                if row['source_pages'] is not None:
                    display+=f'<p>Index count {row["query_total_reported_by_index"]}; {row["source_pages"]} pages reported, at most page one retained. {row["skipped_in_capture"]} captured rows failed validation.</p>'
                display+=media.table('Publication-day evidence (not publisher totals)',('Date','Retained in sample','Topic matches'),
                          ''.join(f'<tr><th scope="row">{e(x["date"])}</th><td>{x["retained"] if x["retained"] is not None else "No evidence"}</td><td>{x["topic_matches"] if x["topic_matches"] is not None else "—"}</td></tr>' for x in row['daily']))
                items=''.join(f'<li>{e(day)} <a href="{e(url)}" rel="noreferrer noopener">{e(title)}</a></li>' for day,title,url in titles[key][:12])
                if items:display+='<details><summary>Matching title references, up to 12</summary><ul>'+items+'</ul></details>'
            display+='</section>'
    return media.layout('Compare institutional topic coverage',display)


def receipts(h):
    cache=getattr(h.server,'eia',None)
    p=cache.state()['blob'] if cache else None
    return eia.validated(p) if p else None,getattr(h.server,'fr',None)


def serve(h):
    try:
        e,f=receipts(h)
        fields=start_fields(e,f)
        if h.command=='GET':return h.reply(200,page(fields))
        if h.headers.get_content_type()!='application/x-www-form-urlencoded' or h.headers.get('Transfer-Encoding') or h.headers.get('Content-Encoding'):
            return h.reply(415,page(fields,error='Use the local form.'))
        lengths=h.headers.get_all('Content-Length') or []
        if len(lengths)!=1 or not re.fullmatch(r'[0-9]{1,5}',lengths[0]) or not 0<int(lengths[0])<=2500:
            return h.reply(413,page(fields,error='Use the bounded local form.'))
        n=int(lengths[0]);data=h.rfile.read(n)
        if len(data)!=n:raise ValueError('Incomplete form.')
        inp=parse_qs(data.decode('ascii'),strict_parsing=True,max_num_fields=6,keep_blank_values=True,errors='strict')
        if set(inp)!={*fields,'output'} or any(len(v)!=1 for v in inp.values()):raise ValueError('Use every control once.')
        vals={k:v[0] for k,v in inp.items()}
        out,titles=report(e,f,**{k:vals[k] for k in fields})
        if vals['output']=='json':return h.reply(200,media.canonical(out)+b'\n','M05-institutional-comparison.json')
        if vals['output']!='html':raise ValueError('Choose view or download.')
        return h.reply(200,page(vals,out,titles))
    except (ValueError,TypeError,KeyError):
        return h.reply(422,page(start_fields(None,None),error='Check the topic, date window, and UTC cutoff. No receipt was replaced.'))
    except (OSError,socket.timeout,sqlite3.Error):
        return h.reply(503,page(start_fields(None,None),error='Saved evidence could not be opened. No other source was substituted.'))
