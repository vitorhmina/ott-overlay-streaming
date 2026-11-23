#!/usr/bin/env python3
"""Summarise a CORE test run from the node logs (/tmp/ott_*.log), for the report.

    sudo python3 collect_results.py            # summary of the logs
    sudo python3 collect_results.py --rates    # also: video packet rates on the path nodes

Prints the metric in use, the VIDEO statistics per client and flow (averages), the
video lines that show a problem, the route changes and failures with their times,
the last PING path of each client and, with --rates, how many video packets each
path node receives and forwards in 5 s (it sends 'video' to the running nodes).
"""
import collections
import os
import pathlib
import re
import sys
import time

TMP = pathlib.Path(os.environ.get("OTT_TMP", "/tmp"))   # override for tests
LINE = re.compile(r"^\[(\d\d:\d\d:\d\d)\] \[(\S+)\] (.*)$")
VIDEO = re.compile(r"VIDEO (\S+): (\d+) frames \(([\d.]+) fps\), (\d+) lost, delay ([\d.]+) ms")
EVENTS = re.compile(r"origin \S+ -> |lost origin|expired|timeout|connection closed|left \(LEAVE\)"
                    r"|no frames for|no complete frame|registered with")
COUNTER = re.compile(r"^\s+(\S+/\S+)\s+received=(\d+)\s+forwarded=(\d+)\s+frames played=(\d+)")
RATE_NODES = ["S16", "O10", "O8", "O7", "O3", "O1", "O2", "O5", "O6", "O9"]


def lines():
    for path in sorted(TMP.glob("ott_*.log")):
        for raw in path.read_text(errors="replace").splitlines():
            m = LINE.match(raw)
            if m:
                yield m.groups()


def summary():
    metric = (TMP / "ott_metric").read_text().strip() if (TMP / "ott_metric").exists() else "?"
    config = (TMP / "ott_config").read_text().strip() if (TMP / "ott_config").exists() else "?"
    print(f"== run: metric={metric} config={config}")

    stats = collections.defaultdict(list)
    problems, events, arrived = [], [], {}
    for t, nid, text in lines():
        v = VIDEO.search(text)
        if v:
            flow, frames, fps, lost, delay = v.groups()
            stats[(nid, flow)].append((t, int(frames), float(fps), int(lost), float(delay)))
            if int(lost):
                problems.append((t, nid, text))
        elif "ARRIVED" in text:
            arrived[(nid, text.split()[1])] = (t, text)
        elif EVENTS.search(text):
            (problems if "VIDEO" in text else events).append((t, nid, text))

    print("\n== VIDEO per client and flow (all 5 s reports; first one may be partial)")
    print(f"   {'node':5} {'flow':8} {'reports':>7} {'avg fps':>8} {'lost':>5} {'avg delay':>10} "
          f"{'min':>6} {'max':>6}  first-last")
    for (nid, flow), rows in sorted(stats.items()):
        fps = sum(r[2] for r in rows) / len(rows)
        lost = sum(r[3] for r in rows)
        delays = [r[4] for r in rows]
        print(f"   {nid:5} {flow:8} {len(rows):7} {fps:8.1f} {lost:5} {sum(delays) / len(delays):9.1f}ms "
              f"{min(delays):6.1f} {max(delays):6.1f}  {rows[0][0]}-{rows[-1][0]}")
    if not stats:
        print("   (none: no client played a flow)")

    print("\n== VIDEO lines with losses or without frames")
    for t, nid, text in sorted(problems):
        print(f"   {t} {nid:4} {text}")
    if not problems:
        print("   (none)")

    print("\n== route changes and failures (in time order)")
    for t, nid, text in sorted(events):
        if "registered with" in text or "origin - -> " in text:   # startup, not a change
            continue
        print(f"   {t} {nid:4} {text}")

    print("\n== last PING that reached each client")
    for (nid, flow), (t, text) in sorted(arrived.items()):
        print(f"   {t} {nid:4} {text}")
    if not arrived:
        print("   (none)")


def counters(nid):
    """Send 'video' to a running node and parse its answer from the log."""
    fifo, log = TMP / f"ott_{nid}.in", TMP / f"ott_{nid}.log"
    if not fifo.exists() or not log.exists():
        return None
    start = log.stat().st_size
    with open(fifo, "w") as f:
        f.write("video\n")
    time.sleep(0.7)
    with open(log, errors="replace") as f:
        f.seek(start)
        answer = f.read()
    if "video packets per flow" not in answer:
        return "no answer (frozen or stopping?)"
    return time.monotonic(), {m.group(1): (int(m.group(2)), int(m.group(3)))
                              for m in map(COUNTER.match, answer.splitlines()) if m}


def rates(span=5.0):
    print("\n== video packets per second on the path nodes (received / forwarded)")
    before = {n: counters(n) for n in RATE_NODES}
    time.sleep(span)
    for n in RATE_NODES:
        after = counters(n)
        if after is None or before[n] is None:
            print(f"   {n:4} (not running)")
            continue
        if isinstance(after, str) or isinstance(before[n], str):
            print(f"   {n:4} {after if isinstance(after, str) else before[n]}")
            continue
        (t0, c0), (t1, c1) = before[n], after
        flows = [f"{flow} {(rx - c0.get(flow, (0, 0))[0]) / (t1 - t0):.0f}/"
                 f"{(fwd - c0.get(flow, (0, 0))[1]) / (t1 - t0):.0f}"
                 for flow, (rx, fwd) in sorted(c1.items())]
        print(f"   {n:4} " + ("   ".join(flows) if flows else "(no video)"))
    print("   (one frame = 2 packets, so a flow at 20 fps is 40 packets/s)")


if __name__ == "__main__":
    summary()
    if "--rates" in sys.argv:
        rates()
