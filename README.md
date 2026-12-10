# Replay Listening Dashboard

Compare listening windows while distinguishing late arrival and missing coverage from observed changes. Run the bundled fictional replay.

## When absence is evidence and when it is a receipt problem

**Data path.** Save a receipt with its availability timestamp and scope → choose a UTC window and as-of cutoff → reject material unavailable at that cutoff → reconcile URL identities and possible syndication → match explicit topic words → return observed counts with coverage qualifiers. Unlike Source Trend Tracker, this dashboard reconstructs what a reviewer could inspect at a particular point in time; it is not a weekday anomaly detector. Similar headlines can surface a syndication candidate but cannot establish that two publishers share an author or origin.

**Failure mode and countercheck.** A canonical URL can reappear under a changed headline. The regression check keeps a conflicted matching identity out of the inferred syndication group instead of counting two headlines as corroboration for one article. Separately, the real receipts showed two matches among six EIA records and zero on the first 24 Federal Register records out of a reported 57. That second result is a page-scoped observation, not a complete institutional comparison. Before any claim about changes in attention, I would require full pagination and fresh receipts, then validate the topic rule on a hand-checked set.

**Reproduce.** With Python 3.12 and a browser, run `python3.12 -B replay_app.py --port 0` from the repository root. Load the supplied fictional receipts, change the cutoff, and review qualification before exporting the source totals. Stop with Ctrl+C. The EIA and [Federal Register](https://www.federalregister.gov/developers/documentation/api/v1/) institutional check used independently retained raw receipts not shipped here; the demo does not fetch them or score sentiment.

## Visual evidence

No screenshot is bundled with this review snapshot. The professional case study retains the existing labeled visual evidence.

[Professional case study](https://app.notion.com/p/43298b9d18098125a89bc6f2c6c1124f)

## Sources and redistribution

Private review snapshot; no public distribution license is granted here.
