#!/usr/bin/env python3
"""Record a failover on one machine and turn it into a GIF for the README.

    python3 failover_gif.py [--out ../../docs/failover.gif]

Runs the main topology with run_local.py's launcher, plays S1/F1 on C21, kills O8 during
playback and records every frame C21 receives, O7's route changes and the PING paths. The
GIF shows the video next to the part of the overlay between S1 and C21, at real speed.
Needs Pillow.
"""
import argparse
import io
import json
import pathlib
import re
import socket
import sys
import tempfile
import threading
import time

from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from run_local import CONFIGS, SRC, Runner, linked, localise  # noqa: E402

sys.path.insert(0, str(SRC))
from messages import send_msg  # noqa: E402
from player import frames  # noqa: E402
from topo import bootstrapper  # noqa: E402

FLOW, CLIENT, VICTIM = "S1/F1", "C21", "O8"
BEFORE, AFTER = 5.0, 7.0          # seconds of video before and after the kill
GIF_FPS = 10
ARRIVED = re.compile(r"PING S1/F1 #\d+ ARRIVED: (\S+)")
SWITCH = re.compile(r"route S1/F1: origin (\S+) -> (\S+)")

# the nodes drawn in the panel, as (column, row), and the links between them
POS = {"S1": (0, 1), "O10": (1, 1), "O8": (2, 0), "O9": (2, 2), "O6": (3, 1),
       "O7": (4, 0), "C21": (5, 0)}


class QuietRunner(Runner):
    """The launcher, writing the node output only to the logs."""

    def _read(self, p, log):
        with log:
            for line in p.stdout:
                log.write(line)
                log.flush()


def follow(path, pattern, events, stop):
    """Record (time, match) for each new line of a log that matches, until stop is set."""
    while not path.exists() and not stop.is_set():
        time.sleep(0.05)
    with open(path, encoding="utf-8", errors="replace") as f:
        while not stop.is_set():
            line = f.readline()
            if not line:
                time.sleep(0.02)
                continue
            m = pattern.search(line)
            if m:
                events.append((time.monotonic(), m))


def record(logdir, base):
    cfg = localise(json.loads((CONFIGS / "underlay_topology_config.json").read_text()), base)
    logdir.mkdir(parents=True, exist_ok=True)
    for old in logdir.glob("ott_*.log"):
        old.unlink()
    path = logdir / "overlay.json"
    path.write_text(json.dumps(cfg, indent=2))

    run = QuietRunner(cfg, path, "hops", logdir)
    boot = bootstrapper(cfg)
    run.start(boot)
    time.sleep(1.0)
    for nid in cfg["nodes"]:
        if nid != boot:
            run.start(nid)

    stop, pings, switches = threading.Event(), [], []
    for nid, pattern, events in ((CLIENT, ARRIVED, pings), ("O7", SWITCH, switches)):
        threading.Thread(target=follow, args=(logdir / f"ott_{nid}.log", pattern, events, stop),
                         daemon=True).start()

    port = cfg["nodes"][CLIENT]["port"] + 2
    for _ in range(100):
        try:
            sock = socket.create_connection(("127.0.0.1", port), timeout=3)
            break
        except OSError:
            time.sleep(0.2)
    else:
        run.stop_all()
        sys.exit(f"{CLIENT} did not open its viewer port")
    sock.settimeout(None)
    send_msg(sock, {"type": "WATCH", "flow": FLOW})
    got_frames = []

    def reader():
        try:
            for jpeg in frames(sock):
                got_frames.append((time.monotonic(), jpeg))
        except OSError:                   # closed at the end of the recording
            pass
    threading.Thread(target=reader, daemon=True).start()

    deadline = time.monotonic() + 30
    while not got_frames and time.monotonic() < deadline:
        time.sleep(0.05)
    if not got_frames:
        run.stop_all()
        sys.exit(f"no video reached {CLIENT}")
    time.sleep(3)                         # let the route settle before the first PING
    run.send("S1", "probe F1")
    t0 = time.monotonic()
    time.sleep(BEFORE)
    run.kill(VICTIM)
    t_kill = time.monotonic()
    run.procs.pop(VICTIM)                 # so that stop_all leaves it alone
    while not [s for s in switches if s[0] >= t_kill] and time.monotonic() < t_kill + 15:
        time.sleep(0.02)
    run.send("S1", "probe F1")            # shows the new path as soon as O7 has switched
    time.sleep(max(0.0, t_kill + AFTER - time.monotonic()))
    end = time.monotonic()
    sock.close()
    stop.set()
    run.stop_all()
    return {"cfg": cfg, "frames": [f for f in got_frames if t0 - 0.5 <= f[0] <= end],
            "start": t0 - 0.5, "kill": t_kill, "end": end,
            "pings": [(t, m.group(1).split(">")) for t, m in pings],
            "switches": [(t, m.group(1), m.group(2)) for t, m in switches if t >= t_kill]}


def font(size):
    try:
        return ImageFont.load_default(size=size)
    except TypeError:                     # Pillow < 10.1
        return ImageFont.load_default()


def render(rec, out):
    links = [(a, b) for a in POS for b in POS if a < b and linked(rec["cfg"], a, b)]
    first = Image.open(io.BytesIO(rec["frames"][0][1]))
    scale = 2
    vw, vh = first.width * scale, first.height * scale
    pw, pad = 470, 16
    W, H = vw + pw + 3 * pad, max(vh, 300) + 2 * pad + 34
    small, big = font(15), font(19)
    green, red, grey, ink = (46, 160, 67), (207, 34, 46), (175, 184, 193), (31, 35, 40)
    initial = rec["pings"][0][1] if rec["pings"] else ["S1", "O10", "O8", "O7", "C21"]

    def xy(n):
        c, r = POS[n]
        x0, y0 = vw + 2 * pad + 30, pad + 70
        return x0 + c * 80, y0 + r * 85

    images, t, i, last = [], rec["start"], 0, None
    gap_ms = max((b[0] - a[0]) * 1000 for a, b in zip(rec["frames"], rec["frames"][1:])
                 if a[0] >= rec["kill"] - 0.2) if rec["frames"] else 0
    while t <= rec["end"]:
        while i < len(rec["frames"]) and rec["frames"][i][0] <= t:
            last = rec["frames"][i]
            i += 1
        img = Image.new("RGB", (W, H), "white")
        d = ImageDraw.Draw(img)
        if last:
            frame = Image.open(io.BytesIO(last[1])).convert("RGB").resize((vw, vh))
            img.paste(frame, (pad, pad))
        d.rectangle([pad - 1, pad - 1, pad + vw, pad + vh], outline=grey)
        d.text((pad, H - pad - 18), f"C21 playing S1/F1   t = {t - rec['start']:4.1f} s",
               fill=ink, font=small)

        killed = t >= rec["kill"]
        path = initial
        for pt, p in rec["pings"]:
            if pt <= t:
                path = p if pt >= rec["kill"] or not killed else path
        if killed and not any(rec["kill"] <= pt <= t for pt, _ in rec["pings"]):
            path = []                     # the old path is broken, the new one not known yet
        switched = [s for s in rec["switches"] if s[0] <= t]
        edges = set(zip(path, path[1:]))
        for a, b in links:
            on = (a, b) in edges or (b, a) in edges
            dead = killed and VICTIM in (a, b)
            d.line([xy(a), xy(b)], fill=red if dead else green if on else grey,
                   width=5 if on else 2)
        for n in POS:
            x, y = xy(n)
            dead = killed and n == VICTIM
            fill = (255, 235, 233) if dead else (218, 251, 225) if n in path else "white"
            d.rounded_rectangle([x - 26, y - 16, x + 26, y + 16], 6, fill=fill,
                                outline=red if dead else ink, width=2)
            d.text((x, y), n, fill=red if dead else ink, font=small, anchor="mm")
            if dead:
                d.text((x, y + 30), "killed", fill=red, font=small, anchor="mm")

        tx, ty = vw + 2 * pad, pad
        if not killed:
            title, colour = "Video reaches C21 through O8", ink
            note = f"O8 is killed at {rec['kill'] - rec['start']:.1f} s"
        elif not switched:
            title, note, colour = f"{VICTIM} killed", "O7 has lost its upstream node", red
        else:
            title, colour = f"O8 killed, O7 switched to {switched[-1][2]}", green
            dt = (switched[-1][0] - rec["kill"]) * 1000
            note = f"{dt:.0f} ms after the kill, longest gap in the video {gap_ms:.0f} ms"
        d.text((tx, ty), title, fill=colour, font=big)
        d.text((tx, ty + 28), note, fill=ink, font=small)
        d.text((tx, H - pad - 18), "path: " + (" > ".join(path) or "-"), fill=ink, font=small)
        images.append(img)
        t += 1 / GIF_FPS

    # one palette for every frame keeps the file small, the test videos have few colours
    sample = Image.new("RGB", (W, 2 * H))
    sample.paste(images[0], (0, 0))
    sample.paste(images[-1], (0, H))             # the last frame has the red of the killed node
    pal = sample.quantize(colors=64)
    images = [im.quantize(palette=pal, dither=Image.Dither.NONE) for im in images]
    images[0].save(out, save_all=True, append_images=images[1:], loop=0,
                   duration=int(1000 / GIF_FPS), optimize=True)
    print(f"{out}: {len(images)} frames, {out.stat().st_size // 1024} KB")


def main():
    ap = argparse.ArgumentParser(description="record a failover as a GIF")
    here = pathlib.Path(__file__).resolve().parent
    ap.add_argument("--out", type=pathlib.Path, default=here.parent.parent / "docs" / "failover.gif")
    ap.add_argument("--base-port", type=int, default=7000)
    ap.add_argument("--logs", type=pathlib.Path,
                    default=pathlib.Path(tempfile.gettempdir()) / "ott-gif")
    args = ap.parse_args()
    rec = record(args.logs, args.base_port)
    k = rec["kill"]
    print(f"{len(rec['frames'])} frames; PINGs {[(round(t - k, 2), p) for t, p in rec['pings']]}; "
          f"switches {[(round(s[0] - k, 2),) + s[1:] for s in rec['switches']]}")
    render(rec, args.out)


if __name__ == "__main__":
    main()
