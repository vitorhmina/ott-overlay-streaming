#!/usr/bin/env python3
"""Record a failover in CORE and turn it into a GIF for the README.

    sudo python3 failover_gif.py --record failover.pickle
    python3 failover_gif.py --render failover.pickle [--out ../../docs/failover.gif]

Recording needs the main topology running in CORE and its nodes started with
run_node.sh. It plays S1/F1 on C21, kills O8 during playback and keeps every frame C21
receives, O7's route changes and the PING paths. The GIF shows the video next to the
part of the overlay between S1 and C21, at real speed. Rendering needs Pillow 10.1 or
newer for the font, so it can be done on another machine.
"""
import argparse
import io
import json
import pathlib
import pickle
import re
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time

TOOLS = pathlib.Path(__file__).resolve().parent
SRC = TOOLS.parent / "src"
sys.path[:0] = [str(TOOLS), str(SRC)]
from messages import send_msg  # noqa: E402
from player import frames  # noqa: E402
from run_local import linked  # noqa: E402
from video import read_mjpeg  # noqa: E402

FLOW, CLIENT, VICTIM = "S1/F1", "C21", "O8"
CLIENT_NODE = "n21"               # C21's name in the CORE topology
VIEWER_PORT = 5002
HEAD = struct.Struct("!dI")       # arrival time and size of each saved frame
BEFORE, AFTER = 5.0, 7.0          # seconds of video before and after the kill
GIF_FPS = 10
ARRIVED = re.compile(r"PING S1/F1 #\d+ ARRIVED: (\S+)")
SWITCH = re.compile(r"route S1/F1: origin (\S+) -> (\S+)")

# the nodes drawn in the panel, as (column, row), and the links between them
POS = {"S1": (0, 1), "O10": (1, 1), "O8": (2, 0), "O9": (2, 2), "O6": (3, 1),
       "O7": (4, 0), "C21": (5, 0)}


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


def watch(out):
    """Runs inside the client's node: save each frame of FLOW with the time it arrived."""
    sock = socket.create_connection(("127.0.0.1", VIEWER_PORT), timeout=3)
    sock.settimeout(None)
    send_msg(sock, {"type": "WATCH", "flow": FLOW})
    with open(out, "wb") as f:
        for jpeg in frames(sock):
            f.write(HEAD.pack(time.monotonic(), len(jpeg)) + jpeg)
            f.flush()


def read_frames(path):
    data, pos, got = path.read_bytes(), 0, []
    while pos + HEAD.size <= len(data):
        t, size = HEAD.unpack_from(data, pos)
        pos += HEAD.size
        if pos + size <= len(data):
            got.append((t, data[pos:pos + size]))
        pos += size
    return got


def lost_frames(got, source):
    """Frames missing from what the client got; the video loops, so gaps wrap around."""
    index = {jpeg: i for i, jpeg in enumerate(source)}
    seen = [index[jpeg] for _, jpeg in got]
    return sum((b - a - 1) % len(source) for a, b in zip(seen, seen[1:]))


def probe():
    pathlib.Path("/tmp/ott_S1.in").write_text("probe F1\n")


def record():
    """Kill O8 in the running CORE session and record what C21 receives."""
    sessions = sorted(pathlib.Path("/tmp").glob("pycore.*"))
    log = pathlib.Path(f"/tmp/ott_{CLIENT}.log")
    if not sessions or not log.exists():
        sys.exit("start the topology in CORE and the nodes with run_node.sh first")
    cfg = json.loads(pathlib.Path(pathlib.Path("/tmp/ott_config").read_text().strip()).read_text())

    stop, pings, switches = threading.Event(), [], []
    for nid, pattern, events in ((CLIENT, ARRIVED, pings), ("O7", SWITCH, switches)):
        threading.Thread(target=follow, args=(pathlib.Path(f"/tmp/ott_{nid}.log"), pattern,
                                              events, stop), daemon=True).start()
    with tempfile.TemporaryDirectory() as tmp:
        raw = pathlib.Path(tmp) / "frames"
        inside = ["vcmd", "-c", str(sessions[0] / CLIENT_NODE), "--"]
        viewer = subprocess.Popen(inside + [sys.executable, "-B", str(TOOLS / "failover_gif.py"),
                                            "--watch", str(raw)])
        time.sleep(3)
        probe()
        t0 = time.monotonic()
        time.sleep(BEFORE)
        subprocess.run(["pkill", "-KILL", "-f", f"ott.py --id {VICTIM}( |$)"], check=True)
        t_kill = time.monotonic()
        while not [s for s in switches if s[0] >= t_kill] and time.monotonic() < t_kill + 15:
            time.sleep(0.02)
        time.sleep(0.5)                   # the new path is active once O7's ACTIVATE reaches it
        probe()
        time.sleep(max(0.0, t_kill + AFTER - time.monotonic()))
        end = time.monotonic()
        subprocess.run(["pkill", "-f", f"failover_gif.py --watch {raw}"])
        viewer.wait()
        stop.set()
        got = [f for f in read_frames(raw) if t0 - 0.5 <= f[0] <= end]
    if not got:
        sys.exit(f"no video reached {CLIENT}")
    video = pathlib.Path(cfg["nodes"]["S1"]["serve"]["F1"])
    if not video.is_absolute():
        video = SRC.parent / "media" / video
    return {"cfg": cfg, "frames": got, "start": t0 - 0.5, "kill": t_kill, "end": end,
            "lost": lost_frames(got, read_mjpeg(video)),
            "pings": [(t, m.group(1).split(">")) for t, m in pings if t >= t0],
            "switches": [(t, m.group(1), m.group(2)) for t, m in switches if t >= t_kill]}


def font(size):
    from PIL import ImageFont
    return ImageFont.load_default(size=size)


def render(rec, out):
    from PIL import Image, ImageDraw

    links = [(a, b) for a in POS for b in POS if a < b and linked(rec["cfg"], a, b)]
    vw, vh = 512, 288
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
    while t <= rec["end"]:
        while i < len(rec["frames"]) and rec["frames"][i][0] <= t:
            last = rec["frames"][i]
            i += 1
        img = Image.new("RGB", (W, H), "white")
        d = ImageDraw.Draw(img)
        if last:
            frame = Image.open(io.BytesIO(last[1])).convert("RGB")
            frame = frame.resize((vw, vh), Image.LANCZOS)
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
            note = f"{dt:.0f} ms after the kill, {rec['lost']} frames lost"
        d.text((tx, ty), title, fill=colour, font=big)
        d.text((tx, ty + 28), note, fill=ink, font=small)
        d.text((tx, H - pad - 18), "path: " + (" > ".join(path) or "-"), fill=ink, font=small)
        images.append(img)
        t += 1 / GIF_FPS

    # one palette for every frame keeps the file small, the test videos have few colours
    sample = Image.new("RGB", (W, 2 * H))
    sample.paste(images[0], (0, 0))
    sample.paste(images[-1], (0, H))             # the last frame has the red of the killed node
    pal = sample.quantize(colors=128)
    images = [im.quantize(palette=pal, dither=Image.Dither.NONE) for im in images]
    images[0].save(out, save_all=True, append_images=images[1:], loop=0,
                   duration=int(1000 / GIF_FPS), optimize=True)
    print(f"{out}: {len(images)} frames, {out.stat().st_size // 1024} KB")


def main():
    ap = argparse.ArgumentParser(description="record a failover in CORE as a GIF")
    what = ap.add_mutually_exclusive_group(required=True)
    what.add_argument("--record", type=pathlib.Path, metavar="FILE")
    what.add_argument("--render", type=pathlib.Path, metavar="FILE")
    what.add_argument("--watch", metavar="FILE", help=argparse.SUPPRESS)
    ap.add_argument("--out", type=pathlib.Path,
                    default=TOOLS.parent.parent / "docs" / "failover.gif")
    args = ap.parse_args()
    if args.watch:
        watch(args.watch)
    elif args.render:
        render(pickle.loads(args.render.read_bytes()), args.out)
    else:
        rec = record()
        args.record.write_bytes(pickle.dumps(rec))
        k, times = rec["kill"], [t for t, _ in rec["frames"]]
        gap = max(b - a for a, b in zip(times, times[1:]))
        print(f"{len(times)} frames, {rec['lost']} lost, longest gap {gap * 1000:.0f} ms; "
              f"PINGs {[(round(t - k, 2), p) for t, p in rec['pings']]}; "
              f"switches {[(round(t - k, 2), a, b) for t, a, b in rec['switches']]}")


if __name__ == "__main__":
    main()
