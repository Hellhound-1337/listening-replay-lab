"""Allowlisted, attended Department of Energy Federal Register metadata capture."""
import argparse
from datetime import date,timedelta
import http.client
import json
from pathlib import Path
import re
from urllib.parse import urlencode,urlsplit

from eia_rss import canonical,digest,require,stamp,timestamp,utcnow

HOST='www.federalregister.gov'
DOCS='https://www.federalregister.gov/developers/documentation/api/v1'
SOURCE='Federal Register API · Department of Energy'
REQUEST_PATH='/api/v1/documents.json'
PROJECTION=('title','publication_date','html_url','document_number')
CAP=25
MAX_PACKET=32768
MAX_RAW=100000


def trial_endpoint(start,end):
    s,e=date.fromisoformat(start),date.fromisoformat(end)
    require(s.isoformat()==start and e.isoformat()==end and 0<(e-s).days<=14,
            'Use a canonical half-open date window of no more than 14 days.')
    q=[('conditions[agencies][]','energy-department'),('conditions[publication_date][gte]',start),
       ('conditions[publication_date][lte]',(e-timedelta(days=1)).isoformat()),('order','newest'),('per_page',CAP)]
    q += [('fields[]',x) for x in PROJECTION]
    return REQUEST_PATH+'?'+urlencode(q)


def strict_json(raw):
    def pairs(ps):
        out={}
        for k,v in ps:
            require(k not in out,'Repeated key in source JSON.')
            out[k]=v
        return out
    return json.loads(raw,object_pairs_hook=pairs,parse_constant=lambda _: (_ for _ in ()).throw(ValueError('Nonfinite source JSON.')))


def record(row,start,end):
    num,title,day,u=(row[k] for k in ('document_number','title','publication_date','html_url'))
    require(all(isinstance(x,str) for x in (num,title,day,u)),'Invalid provider metadata.')
    require(re.fullmatch(r'[0-9]{4}-[A-Z]?[0-9]{3,7}',num) and 3<=len(title)<=300 and title.isprintable(),
            'Invalid provider number or title.')
    d=date.fromisoformat(day)
    p=urlsplit(u)
    require(d.isoformat()==day and start<=day<end and p.scheme=='https' and p.netloc==HOST and not(p.query or p.fragment)
            and re.fullmatch(r'/documents/'+re.escape(day.replace('-','/'))+r'/'+re.escape(num)+r'/[a-zA-Z0-9-]{1,280}',p.path),
            'Record outside scope or unexpected official permalink.')
    return [num,day,title,u]


def normalize(body,start,end,fetched):
    require(0<len(body)<=MAX_RAW,'Federal Register response above the byte cap.')
    trial_endpoint(start,end)
    raw=strict_json(body)
    require(type(raw) is dict and type(raw.get('count')) is int and type(raw.get('total_pages')) is int
            and 0<=raw['count']<=10000 and 0<=raw['total_pages']<=10000 and type(raw.get('results')) is list,
            'Expected bounded provider pagination metadata, not an error page.')
    rows=raw['results'];count=raw['count'];pages=raw['total_pages']
    require(len(rows)==min(count,CAP) and pages in ({0,1} if not count else {(count+CAP-1)//CAP}),
            'Provider result size and page accounting disagree.')
    approved=[]; skipped=0
    for r in rows:
        try:approved.append(record(r,start,end))
        except (KeyError,ValueError,TypeError,AttributeError):skipped+=1
    require(not count or approved,'No approved Federal Register records in a nonempty response.')
    pack={'schema':'m05-fr-energy-metadata.v1','source':SOURCE,'endpoint':'https://'+HOST+trial_endpoint(start,end),
          'receipt_time':stamp(fetched),'start_date':start,'end_date_exclusive':end,'raw_sha256':digest(body),
          'total_count':count,'total_pages':pages,'returned_rows':len(rows),'skipped_rows':skipped,'records':approved}
    return {**pack,'payload_sha256':digest(canonical(pack))}


def validated(blob,expected=None):
    require(0<len(blob)<=MAX_PACKET,'Bounded Federal Register receipt required.')
    if expected:require(digest(blob)==expected,'Retained Federal Register file does not match pin.')
    p=strict_json(blob)
    keys={'schema','source','endpoint','receipt_time','start_date','end_date_exclusive','raw_sha256','total_count',
          'total_pages','returned_rows','skipped_rows','records','payload_sha256'}
    require(type(p) is dict and set(p)==keys and p['schema']=='m05-fr-energy-metadata.v1' and p['source']==SOURCE,
            'Invalid Federal Register receipt.')
    s,e=p['start_date'],p['end_date_exclusive']
    require(p['endpoint']=='https://'+HOST+trial_endpoint(s,e),'Unexpected Federal Register capture request.')
    require(re.fullmatch(r'[0-9a-f]{64}',p['raw_sha256']) and
            p['payload_sha256']==digest(canonical({k:v for k,v in p.items() if k!='payload_sha256'})),
            'Federal Register receipt checksum mismatch.')
    require(type(p['records']) is list and all(type(p[k]) is int and p[k]>=0 for k in ('total_count','total_pages','returned_rows','skipped_rows'))
            and len(p['records'])+p['skipped_rows']==p['returned_rows']==min(CAP,p['total_count']) and p['total_count']<=10000
            and p['total_pages'] in ({0,1} if not p['total_count'] else {(p['total_count']+CAP-1)//CAP}),
            'Invalid Federal Register receipt counts.')
    for num,day,title,u in p['records']:
        record(dict(document_number=num,publication_date=day,title=title,html_url=u),s,e)
    timestamp(p['receipt_time'])
    return p


def read_receipt(path,expected):
    require(re.fullmatch(r'[a-f0-9]{64}',expected or '') and path.is_file() and not path.is_symlink(),'Approve an existing file and exact SHA-256 pin.')
    with path.open('rb') as stream:
        return validated(stream.read(MAX_PACKET+1),expected)


def get(path):
    c=http.client.HTTPSConnection(HOST,timeout=8)
    try:
        c.request('GET',path,headers={'Accept':'application/json','User-Agent':'M05-attended-federal-register/1.0'})
        r=c.getresponse()
        require(r.status==200,f'Federal Register returned HTTP {r.status}; no retry or redirect.')
        require(r.getheader('Content-Type','').split(';')[0].lower().strip()=='application/json','Expected Federal Register JSON.')
        return r.read(MAX_RAW+1)
    finally:c.close()


def capture(path,start,end,fetch=get,clock=utcnow):
    q=trial_endpoint(start,end)
    require(path.parent.is_dir() and not path.parent.is_symlink() and not path.exists() and not path.is_symlink(),
            'Choose a new file inside the permitted existing private folder.')
    packet=normalize(fetch(q),start,end,clock())
    content=canonical(packet)
    validated(content)
    with path.open('xb') as stream:stream.write(content)
    return {'projection_file_sha256':digest(content),'provider_payload_sha256':packet['payload_sha256'],
            'receipt_time':packet['receipt_time'],'query_eligible_total':packet['total_count'],
            'provider_pages':packet['total_pages'],'accepted':len(packet['records'])}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--start',required=True);p.add_argument('--end-exclusive',required=True)
    p.add_argument('--out',type=Path,required=True)
    p.add_argument('--attended-public-request',required=True,action='store_true')
    a=p.parse_args()
    try:print(json.dumps(capture(a.out,a.start,a.end_exclusive),indent=2))
    except (OSError,ValueError,TypeError,AttributeError,http.client.HTTPException) as e:p.exit(1,'No receipt created: '+str(e)+'\n')


if __name__=='__main__':main()
