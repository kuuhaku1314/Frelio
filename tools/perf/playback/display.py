"""Join PresentMon 1.x --qpc_time to IQualProp samples, one PID at a time.

Run against the JSON written by the suite (includes work or is work/result.json).
This does not assume that each Present reaches the monitor. It matches non-dropped
renderer calls separately from the subsequent display decision.
"""
import argparse
import bisect
import csv
from collections import Counter
import json
from pathlib import Path
import re


def describe(xs):
    if not xs:
        return None
    xs=sorted(xs)
    return {label:round(xs[round((len(xs)-1)*p)],4) for label,p in (
        ("min",0),("p01",.01),("p50",.5),("p95",.95),("p99",.99),("max",1))}


def read(path):
    with path.open(encoding="utf-8-sig",newline="") as file:
        for line in csv.DictReader(file):
            yield {k.strip().lower():v.strip() for k,v in line.items() if k and v is not None}


def analyze(path,records):
    r=json.loads(path.read_bytes())
    folder=Path(r.get("work",path.parent))
    hz=r["qpc_hz"]
    text=(folder/"frames.log").read_text(encoding="utf8",errors="replace")
    text=next(t for t in text.split("FrameHandler finish EndFlush()") if "BENCH render 0 " in t)
    render={int(i):(int(n),int(t)) for i,n,t in re.findall(r"BENCH render (\d+) (\d+) \d+ -?\d+ -?\d+ -?\d+ (\d+)",text)}
    leads={int(i):int(n)/1e4 for i,n in re.findall(r"BENCH delivery (\d+) -?\d+ (-?\d+)",text)}
    source={int(n):int(t) for t,n in re.findall(r"@\s*(\d+): Store source frame:\s+(\d+) at",text)}
    source_delay={int(n):(int(t)-source[int(idx)])/1000 for t,n,idx in
                  re.findall(r"@\s*(\d+): Deliver output sample\s+(\d+) from source frame\s+(\d+)",text)
                  if int(idx) in source}
    lo,hi=r["first"],r["last"]
    frames=[i for i in range(lo+1,hi+1) if render[i][0]>render[i-1][0]]
    if len(frames)!=r["drawn"]:
        raise RuntimeError("Need one observation per output and a monotonic IQualProp counter")
    relevant=[row for row in records if int(row["processid"])==r["pid"]]
    if not relevant:
        raise ValueError(f"No PresentMon results for PID {r['pid']}")
    # With v1_metrics QPCTime is the start of the current Present.
    def qpc(row):
        return int(row.get("qpctime",row.get("qpc_time",row.get("timeinqpc",row.get("timeinseconds")))))
    records=[row for row in relevant if render[lo][1]<qpc(row)<=render[hi][1]]
    chains=Counter(row["swapchainaddress"] for row in records)
    if not chains: raise ValueError(f"No presents in range for {r['pid']}")
    chain=chains.most_common(1)[0][0]
    rows=sorted([x for x in records if x["swapchainaddress"]==chain], key=qpc)
    displayed=[x for x in rows if x["dropped"]=="0" and x["msuntildisplayed"] not in ("NA","")]
    def screen(x):
        return qpc(x)*1e3/hz+float(x["msuntildisplayed"])
    times=sorted(screen(x) for x in displayed)
    intervals=[b-a for a,b in zip(times,times[1:])]
    qpcs=[qpc(x) for x in rows]
    source_latency=[]
    clock_offset=[]
    matched=0
    for i in frames:
        a,b=render[i-1][1],render[i][1]
        start=bisect.bisect_right(qpcs,a)
        end=bisect.bisect_right(qpcs,b)
        if end-start!=1:continue
        matched+=1
        row=rows[start]
        if row["dropped"]!="0" or row["msuntildisplayed"] in ("NA",""):continue
        dt=screen(row)-b*1e3/hz
        if i in source_delay:source_latency.append(source_delay[i]+dt)
        if i in leads:clock_offset.append(dt-leads[i])
    return dict(test=path.parent.name,case=path.stem,pid=r["pid"],target=r["output"]["fps"],
                delivered=r["delivered"],drawn=r["drawn"],renderer_drops=r["dropped"],
                visible=r["window"]["visible"],uncovered=r["window"]["center_uncovered"],
                chain_counts=dict(chains),matched=matched,presents=len(rows),displayed=len(times),
                dropped_by_display=sum(x["dropped"]=="1" for x in rows),
                displayed_per_second=round(len(times)/r["seconds"],3),
                present_modes=dict(Counter(x["presentmode"] for x in rows)),
                intervals_ms=describe(intervals),interval_histogram=dict(Counter(round(x,1) for x in intervals).most_common(10)),
                until_displayed_ms=describe([float(x["msuntildisplayed"]) for x in displayed]),
                source_to_display_ms=describe(source_latency),display_minus_clock_pts_ms=describe(clock_offset))


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv",type=Path)
    parser.add_argument("runs",type=Path,nargs="+")
    parser.add_argument("--output",type=Path,required=True)
    params=parser.parse_args()
    rows=list(read(params.csv))
    results=[]
    for path in params.runs:
        r=analyze(path,rows)
        results.append(r)
        print(path.parent.name,*(r[k] for k in ("drawn","matched","presents","displayed","displayed_per_second","dropped_by_display")))
    params.output.write_text(json.dumps(results,indent=2),encoding="utf8")
