"""Compare typed, non-textual fictional subjects over a bounded replay timeline."""
import argparse
import hashlib
import html
import json
from pathlib import Path
import sys

import m05
import replay_app as app
from topic_compare import compare_verified

# Internal labels only; user input has no free-form post or account fields.
TOPIC = {"shipping":"shipping", "quality":"quality", "pricing":"pricing", "unknown":"message"}
SENTIMENT = {"positive":"good", "negative":"bad", "mixed":"good bad", "unknown":"undetermined"}


def normalize(data):
    if not 0 < len(data) <= m05.MAX_BYTES:
        raise ValueError("Use a nonempty typed fixture up to 512 KiB.")
    def pairs(rows):
        d = dict(rows)
        if len(d) != len(rows):
            raise ValueError("Duplicate fixture field.")
        return d
    try:
        obj = json.loads(data.decode("utf-8"), object_pairs_hook=pairs)
        if type(obj) is not dict or set(obj) != {"posts","heartbeats"}:
            raise ValueError()
        if any(type(obj[k]) is not list or len(obj[k]) > 4000 for k in obj):
            raise ValueError()
        out = {"heartbeats":obj["heartbeats"],"posts":[]}
        for post in obj["posts"]:
            if type(post) is not dict or set(post) != {"source","id","event","received","topic","sentiment"}:
                raise ValueError()
            key, tone = post["topic"],post["sentiment"]
            if type(key) is not str or type(tone) is not str or key not in TOPIC or tone not in SENTIMENT:
                raise ValueError()
            out["posts"].append({**{k:post[k] for k in ("source","id","event","received")},
                                 "text":TOPIC[key]+" "+SENTIMENT[tone]})
        return out,m05.verify(out)
    except (ValueError,TypeError,RecursionError):
        raise ValueError("Invalid typed fictional fixture. Use only the documented fields, enums, IDs and UTC timestamps.") from None


def build(data,start,end,step,topics):
    times=app.timestamps(start,end,step)
    raw,checked=normalize(data)
    digest=hashlib.sha256(data).hexdigest()
    snaps=[]
    for t in times:
        stamp=t.strftime("%Y-%m-%dT%H:%M:%SZ")
        snaps.append(compare_verified(raw,checked,t,stamp,topics,"typed-fictional",
                                      "typed input posts array",digest))
    obj={"schema":"m05-typed-topic-replay-v1","scope":snaps[0]["scope"],"input_sha256":digest,
         "selected_topics":topics,"time":{"start":start,"end":end,"step_minutes":int(step)},
         "snapshots":snaps,"external_actions":0}
    return {**obj,"canonical_payload_sha256":hashlib.sha256(app.canon(obj)).hexdigest()}


def page(r):
    e=lambda x:html.escape(str(x),quote=True)
    dash=lambda x:"Unavailable" if x is None else str(x)
    out=['''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>M05 typed fictional replay</title><style>body{font:16px/1.5 system-ui;color:#172033;margin:1rem auto;padding:0 1rem;max-width:55rem}details,section{margin:1rem 0}a,summary{padding:.2rem}td,th{text-align:left;padding:.25rem}code{overflow-wrap:anywhere}:target{outline:2px solid #1d4ed8}.scroll{overflow:auto}</style></head><body><main>
<h1>M05 · Typed fictional topic replay</h1><p>No collection, notifications or public sentiment measurement.</p>''',
        f'<p>Input SHA-256: <code>{r["input_sha256"]}</code></p><p>Audit SHA-256: <code>{r["canonical_payload_sha256"]}</code></p>',
        '<nav aria-label="Replay times and topics">']
    for i,s in enumerate(r["snapshots"]):
        items=" ".join(f'<a href="#t{i}-{e(x)}">{e(x)}</a>' for x in r["selected_topics"])
        out.append(f'<p><a href="#t{i}">{e(s["as_of_utc"])}</a> · {items} · <a href="#t{i}-freshness">freshness</a></p>')
    out.append("</nav>")
    for i,s in enumerate(r["snapshots"]):
        matched=", ".join(s["matched_sources"]) or "none; comparison unavailable"
        out.append(f'<section id="t{i}"><h2>{e(s["as_of_utc"])}</h2><p>Matched sources: {e(matched)}.</p>')
        out.append(f'<section id="t{i}-freshness"><h3>Freshness and quarantine</h3><ul>')
        for source in s["source_reports"]:
            for win,v in source["windows"].items():
                diag=s["receipt_timing_by_source"][source["source"]][win]
                age=dash(v["minutes_since_latest_ok_in_window"])
                out.append(f'<li>{e(source["source"])} {e(win)}: {v["heartbeats_ok"]}/10 healthy; '
                           f'latest OK age at window end {e(age)} min; {diag["contradictory_heartbeat_slots"]} contradictory slots; '
                           f'{diag["pending_post_rows"]} pending and {diag["late_visible_post_rows"]} late post rows.</li>')
        out.append("</ul><details><summary>Excluded input post references</summary><ul>")
        for x in s["trace_exclusions"]:
            out.append(f'<li>{e(x["kind"])}: {e(x["post_rows_1_based"])}</li>')
        out.append("</ul></details></section>")
        for x in s["comparisons"]:
            out.append(f'<section id="t{i}-{e(x["topic"])}"><h3>{e(x["topic"])}</h3>')
            for win in ("prior","current"):
                v=x[win]
                cell="Unavailable" if v["share"] is None else f'{v["topic_posts"]}/{v["all_eligible_posts"]}'
                out.append(f'<p>{win}: {cell}</p><details><summary>{win} evidence rows</summary>'
                           f'<p>Topic: {e(v["topic_post_rows_1_based"])}. Denominator: {e(v["denominator_post_rows_1_based"])}.</p></details>')
            out.append(f'<p>Share change: {e(dash(x["share_delta"]))}.</p></section>')
        out.append("</section>")
    out.append("</main></body></html>")
    return "\n".join(out)+"\n"


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--input",type=Path,required=True)
    p.add_argument("--start",required=True)
    p.add_argument("--end",required=True)
    p.add_argument("--step",default="1")
    p.add_argument("--topic",choices=tuple(m05.TOPICS),action="append")
    p.add_argument("--format",choices=("html","json"),default="html")
    a=p.parse_args()
    topics=a.topic or ["shipping","quality"]
    try:
        if not 2<=len(topics)<=3 or len(set(topics))!=len(topics):
            raise ValueError("Choose two or three distinct listed topics.")
        if not a.input.is_file() or a.input.is_symlink():
            raise ValueError("Choose a regular local typed fixture.")
        with a.input.open("rb") as f:data=f.read(m05.MAX_BYTES+1)
        r=build(data,a.start,a.end,a.step,topics)
    except (ValueError,OSError) as e:
        p.exit(2,f"M05 typed replay refused: {e if isinstance(e,ValueError) else 'Could not read the input fixture.'}\n")
    if a.format=="json":sys.stdout.buffer.write(app.canon(r)+b"\n")
    else:print(page(r),end="")


if __name__=="__main__":main()
