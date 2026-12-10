"""Compare fixed fictional listening topics at a UTC replay minute, offline."""
import argparse
from collections import defaultdict
from fractions import Fraction
import hashlib
import sys
import m05
import replay_app as app

PINS = {
    "demo": "8bcedc2cacb838eb172269b7e2e165b16c4364c049f829581e12b4dc8824aaf4",
    "late": "97e37b0b6616278dc9a400c3b62faf78df792558d80623da0518f7f8af7e2e9a",
}
MINUTE = "2034-04-01T12:20:00Z"
END = "2034-04-01T12:22:00Z"


def trace(checked, t):
    groups = defaultdict(list)
    exclusions = []
    for line, (row, event, received) in enumerate(checked["posts"], 1):
        if received <= t:
            groups[row["source"], row["id"]].append((line, row, event))
        elif m05.window(event, t):
            exclusions.append({"kind": "pending", "post_rows_1_based": [line]})
    accepted = defaultdict(list)
    for (source, _), rows in sorted(groups.items()):
        if not any(m05.window(event, t) for _, _, event in rows):
            continue
        lines = [line for line, _, _ in rows]
        if len({(ev, r["text"]) for _, r, ev in rows}) > 1:
            exclusions.append({"kind": "conflicting_id", "post_rows_1_based": lines})
            continue
        _, row, ev = rows[0]
        window = m05.window(ev, t)
        if window:
            topic, _ = m05.classify(row["text"])
            accepted[source, window].append((topic, lines[0]))
            if len(lines) > 1:
                exclusions.append({"kind": "duplicate", "post_rows_1_based": lines[1:]})
    return accepted, exclusions


def compare(scenario, as_of, topics):
    if scenario not in PINS or not 2 <= len(topics) <= len(m05.TOPICS) or len(set(topics)) != len(topics) or not all(x in m05.TOPICS for x in topics):
        raise ValueError("Select a fixed scenario and two or three distinct listed topics.")
    t = app.timestamps(as_of, as_of, "1")[0]
    if not m05.instant(MINUTE) <= t <= m05.instant(END):
        raise ValueError(f"Choose a UTC minute from {MINUTE} through {END}.")
    fixture = app.SCENARIOS[scenario][1]
    with (app.ROOT / "fixtures" / fixture).open("rb") as f:
        data = f.read(m05.MAX_BYTES + 1)
    digest = hashlib.sha256(data).hexdigest()
    if digest != PINS[scenario]:
        raise ValueError("Fixed fixture SHA-256 mismatch.")
    raw, checked = app.load(data)
    return compare_verified(raw, checked, t, as_of, topics, scenario, f"fixtures/{fixture}", digest)


def compare_verified(raw, checked, t, as_of, topics, scenario, fixture, digest):
    """Shared matched-source policy for validated, normalized fictional replay."""
    replay = m05.replay(raw, as_of)
    matched = [s["source"] for s in replay["source_reports"]
               if s["signal_status"] == "evaluated_complete_windows"]
    accepted, exclusions = trace(checked, t)
    for s in replay["source_reports"]:
        for w, v in s["windows"].items():
            if len(accepted[s["source"], w]) != v["posts"]:
                raise ValueError("Evidence disagrees with the replay denominator.")
    results = []
    for topic in topics:
        record = {"topic": topic}
        rates = {}
        for w in ("prior", "current"):
            all_posts = [(src, found, row) for src in matched for found, row in accepted[src, w]]
            n = len(all_posts)
            refs = sorted(row for _, found, row in all_posts if topic == found)
            rates[w] = Fraction(len(refs), n) if n else None
            record[w] = {"topic_posts": len(refs) if matched else None,
                         "all_eligible_posts": n if matched else None,
                         "share": str(rates[w]) if n else None,
                         "denominator_post_rows_1_based": sorted(row for _, _, row in all_posts),
                         "topic_post_rows_1_based": refs}
        record["share_delta"] = (str(rates["current"] - rates["prior"])
                                 if all(x is not None for x in rates.values()) else None)
        results.append(record)
    payload = {"schema": "m05-topic-comparison-v1", "scope": replay["scope"], "scenario": scenario,
               "as_of_utc": as_of, "fixture": fixture, "fixture_sha256": digest,
               "matched_sources": matched, "source_reports": replay["source_reports"],
               "receipt_timing_by_source": app.diag(checked, t), "trace_exclusions": exclusions,
               "comparisons": results, "notification_actions": 0,
               "interpretation": "Both windows use the same complete sources. Denominator is all accepted posts including unclassified posts, not total public conversations. null means unavailable. Shares and deltas are exact fractions. Evidence indexes are 1-based positions in the fixture posts array; no post text exported."}
    return {**payload, "canonical_payload_sha256": hashlib.sha256(app.canon(payload)).hexdigest()}


def report(r):
    matched = ", ".join(r["matched_sources"]) or "none; comparison unavailable"
    lines = [r["scope"], f"{r['as_of_utc']} | {r['scenario']} | Matched sources: {matched}"]
    for s in r["source_reports"]:
        source = s["source"]
        for w in ("prior", "current"):
            v = s["windows"][w]
            d = r["receipt_timing_by_source"][source][w]
            age = v["minutes_since_latest_ok_in_window"]
            lines.append(f"{source} {w}: {v['heartbeats_ok']}/10 healthy; latest healthy age "
                         f"{age if age is not None else 'unavailable'} minutes at window end; "
                         f"{d['contradictory_heartbeat_slots']} contradictory heartbeat slots; "
                         f"{d['late_visible_post_rows']} late / {d['pending_post_rows']} pending post rows.")
    for row in r["comparisons"]:
        def cell(x):
            return "unavailable" if x["share"] is None else f"{x['topic_posts']}/{x['all_eligible_posts']}"
        delta = row["share_delta"] if row["share_delta"] is not None else "unavailable"
        lines.append(f"{row['topic']}: {cell(row['prior'])} prior -> {cell(row['current'])} current; share delta {delta}.")
    lines += [r["interpretation"], f"Fixture SHA-256: {r['fixture_sha256']}",
              f"Audit SHA-256: {r['canonical_payload_sha256']}", "No collection or notifications."]
    return "\n".join(lines)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--scenario", choices=tuple(PINS), default="late")
    p.add_argument("--as-of", default=MINUTE)
    p.add_argument("--topic", choices=tuple(m05.TOPICS), action="append")
    p.add_argument("--format", choices=("report", "json"), default="report")
    a = p.parse_args()
    try:
        r = compare(a.scenario, a.as_of, a.topic or ["shipping", "quality"])
    except (OSError, ValueError) as e:
        p.exit(2, f"Comparison refused: {e}\n")
    if a.format == "json":
        sys.stdout.buffer.write(app.canon(r) + b"\n")
    else:
        print(report(r))


if __name__ == "__main__":
    main()
