"""M05 timestamped fictional social replay; no collection or notifications."""
import argparse,collections,datetime as dt,html,json,re
import sys
from pathlib import Path

SOURCES=('fixture-forum','fixture-board')
TOPICS={'shipping':{'shipping','delivery','tracking','courier'},'quality':{'quality','seam','durable','finish'},
        'pricing':{'price','pricing','discount','cost'}}
POS={'great','helpful','love','excellent','good'}
NEG={'terrible','poor','bad','hate','broken'}
NEGATIONS={'no','not','never','hardly'}
MAX_BYTES=524288
UTC=dt.timezone.utc
M=dt.timedelta(minutes=1)
TS=re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z',re.ASCII)
ID=re.compile(r'ev-[0-9]{4}',re.ASCII)

def instant(s):
    if not isinstance(s,str) or not TS.fullmatch(s):
        raise ValueError('expected ISO UTC timestamp')
    return dt.datetime.fromisoformat(s[:-1]+'+00:00')

def classify(text):
    tokens=set(re.findall(r'[a-z]+',text.lower(),re.ASCII))
    subjects=[name for name,keys in TOPICS.items() if keys&tokens]
    topic=subjects[0] if len(subjects)==1 else 'unknown'
    p,n=bool(POS&tokens),bool(NEG&tokens)
    sentiment='unknown' if tokens&NEGATIONS else 'mixed' if p and n else 'positive' if p else 'negative' if n else 'unknown'
    return topic,sentiment

def verify(raw):
    if not isinstance(raw,dict) or set(raw)!={'posts','heartbeats'}:
        raise ValueError('invalid replay structure')
    if any(type(raw[k]) is not list or len(raw[k])>4000 for k in raw):
        raise ValueError('invalid replay length')
    checked={}
    for k,fields in [('posts',{'source','id','event','received','text'}),('heartbeats',{'source','event','received','state'})]:
        out=[]
        for x in raw[k]:
            if not isinstance(x,dict) or set(x)!=fields or x['source'] not in SOURCES:
                raise ValueError('invalid replay event')
            e,r=instant(x['event']),instant(x['received'])
            if r<e: raise ValueError('received before event')
            if k=='posts':
                if not isinstance(x['id'],str) or not ID.fullmatch(x['id']) or not isinstance(x['text'],str) or not 1<=len(x['text'])<=500:
                    raise ValueError('invalid post')
            elif x['state'] not in ('ok','down') or e.second!=0:
                raise ValueError('invalid heartbeat')
            out.append((x,e,r))
        checked[k]=out
    return checked

def window(e,t):
    return 'current' if t-10*M<e<=t else 'prior' if t-20*M<e<=t-10*M else None

def replay(raw,as_of):
    t=instant(as_of)
    if t.second!=0:raise ValueError('as-of must be minute aligned')
    v=verify(raw)
    visible=collections.defaultdict(list)
    future=0
    for row,e,r in v['posts']:
        if e>t or r>t:
            future+=1
        else:visible[(row['source'],row['id'])].append((row,e))
    exact=conflicts=0
    classified=collections.defaultdict(list)
    for (source,_),group in sorted(visible.items()):
        signatures={(e,row['text']) for row,e in group}
        if len(signatures)>1:
            conflicts+=1
            continue
        exact+=len(group)-1
        row,e=group[0]; w=window(e,t)
        if w: classified[(source,w)].append(classify(row['text']))
    health=collections.defaultdict(set)
    for row,e,r in v['heartbeats']:
        if r<=t and window(e,t): health[(row['source'],e)].add(row['state'])
    details=[]
    signals=[]
    for source in SOURCES:
        windows={}
        for index,key in enumerate(('current','prior')):
            end=t-index*10*M
            probes=[health.get((source,end-i*M),set()) for i in range(10)]
            count=collections.Counter('ok' if p=={'ok'} else 'down' if 'down' in p else 'missing' for p in probes)
            obs=classified[(source,key)]
            ts=collections.Counter(a for a,b in obs)
            ss=collections.Counter(b for a,b in obs)
            latest=next((i for i,p in enumerate(probes) if p=={'ok'}),None)
            windows[key]={'posts':len(obs),'topics':dict(sorted(ts.items())),'sentiment':dict(sorted(ss.items())),
                          'heartbeats_expected':10,'heartbeats_ok':count['ok'],'heartbeats_down':count['down'],
                          'heartbeats_missing':count['missing'],'minutes_since_latest_ok_in_window':latest,
                          'coverage':'complete' if count['ok']==10 else 'degraded'}
        one,old=windows['current'],windows['prior']
        if one['coverage']==old['coverage']=='complete':
            for topic in TOPICS:
                c,p=one['topics'].get(topic,0),old['topics'].get(topic,0)
                if c>=4 and p>=1 and c>=2*p:
                    signals.append({'source':source,'topic':topic,'current':c,'prior':p,'status':'replay_signal_only'})
        details.append({'source':source,'windows':windows,
                        'signal_status':'evaluated_complete_windows' if one['coverage']==old['coverage']=='complete'
                           else 'suppressed_incomplete_coverage'})
    return {'scope':'SYNTHETIC REPLAY ONLY — not live, not representative of public sentiment',
            'as_of_utc':as_of,'window_minutes':10,'source_reports':details,'replay_signals':signals,
            'exclusions':{'not_yet_visible_post_rows':future,'exact_duplicate_rows':exact,
                          'conflicting_post_ids_quarantined':conflicts},
            'notification_actions':0}

def render(r):
    esc=lambda x:html.escape(str(x),quote=True)
    def freq(d):return ', '.join(k+': '+str(v) for k,v in d.items()) or 'none observed'
    rows=[]
    for src in r['source_reports']:
        for name,v in src['windows'].items():
            fresh=v['minutes_since_latest_ok_in_window']
            cols=[name,v['coverage'],str(v['heartbeats_ok'])+'/10',v['heartbeats_down'],v['heartbeats_missing'],
                  'none' if fresh is None else str(fresh)+' min',v['posts'],freq(v['topics']),freq(v['sentiment'])]
            rows.append('<tr><th scope="row">'+esc(src['source'])+'</th>'+
                        ''.join('<td>'+esc(x)+'</td>' for x in cols)+'</tr>')
    sig=''.join('<li>'+esc(x['source'])+' · '+esc(x['topic'])+': '+str(x['prior'])+' → '+str(x['current'])+'</li>'
                for x in r['replay_signals']) or '<li>No eligible signals.</li>'
    disabled=''.join('<li>'+esc(x['source'])+': comparisons suppressed for incomplete coverage.</li>'
                     for x in r['source_reports'] if x['signal_status']=='suppressed_incomplete_coverage')
    headers=('Source','Window','Coverage','Healthy','Down','Missing','Last healthy age at window end','Observed posts','Topics','Sentiment')
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'">'
            '<title>M05 · Synthetic Listening Replay</title><style>body{font:16px/1.6 system-ui;color:#172033;'
            'max-width:76rem;margin:2rem auto;padding:0 1rem}th,td{text-align:left;padding:.45rem;'
            'border-bottom:1px solid #64748b;vertical-align:top}.box{overflow:auto}.box:focus-visible{outline:3px solid #1d4ed8}'
            'caption{text-align:left;font-weight:bold}</style></head><body><main><h1>M05 · Synthetic Listening Replay</h1>'
            '<p><strong>'+esc(r['scope'])+'</strong></p><p>As of '+esc(r['as_of_utc'])+'</p>'
            '<div class="box" tabindex="0" aria-label="Scrollable source health table"><table><caption>Two 10-minute replay windows</caption><thead><tr>'
            +''.join('<th scope="col">'+esc(x)+'</th>' for x in headers)+'</tr></thead><tbody>'+''.join(rows)+'</tbody></table></div>'
            '<h2>Replay-only signals</h2><ul>'+sig+disabled+'</ul><p>No notifications were sent.</p></main></body></html>')

def main():
    if sys.argv[1:2]==['metadata-refresh']:
        from media_watch import cli_refresh
        return cli_refresh(sys.argv[2:])
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('replay',type=Path)
    p.add_argument('--as-of',default='2034-04-01T12:20:00Z')
    p.add_argument('--format',choices=('json','html'),default='json')
    a=p.parse_args()
    try:
        with a.replay.open('rb') as f:b=f.read(MAX_BYTES+1)
        if len(b)>MAX_BYTES:raise ValueError('replay too large')
        r=replay(json.loads(b.decode('utf-8')),a.as_of)
    except (OSError,ValueError,TypeError):
        p.exit(2,'Cannot read replay or validate synthetic input.\n')
    print(render(r) if a.format=='html' else json.dumps(r,indent=2,ensure_ascii=False,allow_nan=False))
if __name__=='__main__':main()
