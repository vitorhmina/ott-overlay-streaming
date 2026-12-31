#!/usr/bin/env python3
"""Run a whole overlay on one machine, without CORE.

    python3 run_local.py [CONFIG] [--metric hops|delay] [--base-port 6000]

CONFIG is a name in config/ or a path (default: the main topology). Every node runs as
its own process on 127.0.0.1, with ports BASE, BASE+10, ... in the config's order, so the
links are the same as in CORE but have no delay or loss. Each node's log is written to
ott_<ID>.log in the log folder, which collect_results.py reads with OTT_TMP set to it.

Commands, typed here:
    ID COMMAND           send a console command to a node, e.g. O7 routes, C19 play S1/F1
    kill ID [clean]      crash a node (clean: leave with LEAVE)
    start ID             start it again
    delay A B MS         slow the link between A and B by MS each way (0 to restore)
    watch ID S/F [--headless]   open a window playing a flow on a node
    logs on|off          show or hide the PING and VIDEO lines (always kept in the logs)
    quit
"""
import argparse
import json
import pathlib
import subprocess
import sys
import tempfile
import threading
import time

SRC = pathlib.Path(__file__).resolve().parent.parent / "src"
CONFIGS = SRC.parent / "config"
sys.path.insert(0, str(SRC))

from topo import bootstrapper  # noqa: E402

QUIET = ("] PING ", "] VIDEO ")    # the periodic lines hidden by 'logs off'


def localise(cfg, base):
    """Move every node to 127.0.0.1 with ports of its own: PORT, +1 (video) and +2 (viewers)."""
    cfg = json.loads(json.dumps(cfg))
    for i, info in enumerate(cfg["nodes"].values()):
        info["ip"], info["port"] = "127.0.0.1", base + 10 * i
    return cfg


def linked(cfg, a, b):
    """Are a and b neighbours? A link may be listed on either of its two nodes."""
    nodes = cfg["nodes"]
    return a in nodes and b in nodes and (b in nodes[a].get("neighbors", [])
                                          or a in nodes[b].get("neighbors", []))


def node_args(cfg, path, nid, metric):
    info, boot = cfg["nodes"][nid], bootstrapper(cfg)
    args = ["--id", nid, "--port", str(info["port"]), "--metric", metric]
    if nid == boot:
        args += ["--config", str(path)]
    else:
        args += ["--bootstrap", f"127.0.0.1:{cfg['nodes'][boot]['port']}"]
    serve = info.get("serve", [])
    for flow in serve:
        args += ["--serve", f"{flow}={serve[flow]}" if isinstance(serve, dict) else flow]
    for item in info.get("play", []):
        args += ["--play", item]
    return args


class Runner:
    def __init__(self, cfg, path, metric, logdir):
        self.cfg, self.path, self.metric, self.logdir = cfg, path, metric, logdir
        self.procs = {}
        self.show_all = False
        self.lock = threading.Lock()

    def start(self, nid):
        if nid in self.procs and self.procs[nid].poll() is None:
            print(f"{nid} is already running")
            return
        cmd = [sys.executable, "-u", "-B", str(SRC / "ott.py")] + \
              node_args(self.cfg, self.path, nid, self.metric)
        p = subprocess.Popen(cmd, cwd=SRC, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                             errors="replace", bufsize=1)
        self.procs[nid] = p
        log = open(self.logdir / f"ott_{nid}.log", "a", encoding="utf-8")
        threading.Thread(target=self._read, args=(p, log), daemon=True).start()

    def _read(self, p, log):
        with log:
            for line in p.stdout:
                log.write(line)
                log.flush()
                if self.show_all or not any(q in line for q in QUIET):
                    with self.lock:
                        sys.stdout.write(line)
                        sys.stdout.flush()

    def send(self, nid, text):
        p = self.procs.get(nid)
        if p is None or p.poll() is not None:
            print(f"{nid} is not running")
            return
        try:
            p.stdin.write(text + "\n")
            p.stdin.flush()
        except OSError:
            print(f"{nid} is not running")

    def kill(self, nid, clean=False):
        p = self.procs.get(nid)
        if p is None or p.poll() is not None:
            print(f"{nid} is not running")
        elif clean:
            self.send(nid, "quit")
        else:
            p.kill()
            print(f"{nid} killed")

    def watch(self, nid, args):
        port = self.cfg["nodes"][nid]["port"] + 2
        subprocess.Popen([sys.executable, "-B", str(SRC / "player.py")] + args +
                         ["--port", str(port)], cwd=SRC)

    def stop_all(self):
        for nid in self.procs:
            self.send(nid, "quit")
        deadline = time.monotonic() + 3
        for p in self.procs.values():
            try:
                p.wait(max(0.1, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                p.kill()


def main():
    ap = argparse.ArgumentParser(description="run an overlay on one machine")
    ap.add_argument("config", nargs="?", default="underlay_topology_config",
                    help="name in config/ or path to a config")
    ap.add_argument("--metric", choices=["hops", "delay"], default="hops")
    ap.add_argument("--base-port", type=int, default=6000)
    ap.add_argument("--logs", type=pathlib.Path,
                    default=pathlib.Path(tempfile.gettempdir()) / "ott-local",
                    help="folder for the node logs")
    args = ap.parse_args()

    src = pathlib.Path(args.config)
    if not src.suffix:
        src = CONFIGS / f"{args.config}.json"
    cfg = localise(json.loads(src.read_text()), args.base_port)
    args.logs = args.logs.resolve()  # the nodes run from another folder
    args.logs.mkdir(parents=True, exist_ok=True)
    for old in args.logs.glob("ott_*.log"):
        old.unlink()
    path = args.logs / "overlay.json"
    path.write_text(json.dumps(cfg, indent=2))
    (args.logs / "ott_metric").write_text(args.metric)
    (args.logs / "ott_config").write_text(str(src))

    run = Runner(cfg, path, args.metric, args.logs)
    boot = bootstrapper(cfg)
    run.start(boot)
    time.sleep(1.0)                  # the others retry anyway, this only keeps the log short
    for nid in cfg["nodes"]:
        if nid != boot:
            run.start(nid)
    print(f"{len(cfg['nodes'])} nodes started, logs in {args.logs}. "
          f"Type 'ID command' (e.g. O7 routes) or 'help'.")

    try:
        for line in sys.stdin:
            words = line.split()
            if not words:
                continue
            head, rest = words[0], words[1:]
            if head == "quit":
                break
            elif head == "help":
                print(__doc__.split("Commands, typed here:\n", 1)[1])
            elif head == "logs" and rest in (["on"], ["off"]):
                run.show_all = rest == ["on"]
            elif head == "delay" and len(rest) == 3 and linked(cfg, rest[0], rest[1]):
                a, b, ms = rest
                run.send(a, f"delay {b} {ms}")
                run.send(b, f"delay {a} {ms}")
            elif head == "delay":
                print("usage: delay A B MS, where A and B are neighbours")
            elif head in ("kill", "start", "watch") and rest and rest[0] in cfg["nodes"]:
                if head == "kill":
                    run.kill(rest[0], rest[1:] == ["clean"])
                elif head == "start":
                    run.start(rest[0])
                else:
                    run.watch(rest[0], rest[1:])
            elif head in cfg["nodes"] and rest:
                run.send(head, " ".join(rest))
            else:
                print("unknown command, try 'help'")
    except KeyboardInterrupt:
        pass
    run.stop_all()


if __name__ == "__main__":
    main()
