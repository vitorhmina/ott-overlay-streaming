#!/usr/bin/env python3
"""OTT node entry point.

Bootstrapper (reads the overlay from the config file):
    python3 ott.py --id S1 --config config/cenario1.json
Other nodes (ask the bootstrapper for their neighbors):
    python3 ott.py --id O1 --bootstrap 10.0.10.10
Manual mode (no bootstrapper):
    python3 ott.py --id O1 --connect 10.0.10.10 [--connect IP ...]

Routes: --serve FLOW[=FILE] (repeatable) announces a flow as its server and streams the
    MJPEG FILE (a name in media/ or a path) to the clients that play it;
    --play SERVER/FLOW activates the flow as soon as its route is announced (client);
    --metric hops|delay picks the route metric.

Console commands: hello, peers, nodes (bootstrapper only), routes, video,
                  play [S/F], stop [S/F], probe F (server only),
                  delay NEIGHBOR MS (adds delay to the link, for tests on one machine), quit
"""
import argparse
import hashlib
import pathlib
import sys

from bootstrap import Bootstrapper
from node import DEFAULT_PORT, Node, log


def code_version():
    """Hash of the .py files: the same value on every node means the same code."""
    h = hashlib.md5()
    for p in sorted(pathlib.Path(__file__).resolve().parent.glob("*.py")):
        h.update(p.read_bytes())
    return h.hexdigest()[:8]


def parse_addr(text, default_port):
    ip, _, port = text.partition(":")
    return ip, int(port or default_port)


def main():
    ap = argparse.ArgumentParser(description="OTT overlay node")
    ap.add_argument("--id", help="node name (S1, O1, C1, ...)")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--config", metavar="FILE",
                    help="this node is the bootstrapper and reads the overlay from FILE")
    ap.add_argument("--bootstrap", metavar="IP[:PORT]",
                    help="bootstrapper address to get the neighbors from")
    ap.add_argument("--connect", action="append", default=[], metavar="IP[:PORT]",
                    help="manual mode: neighbor to connect to (repeatable)")
    ap.add_argument("--serve", action="append", default=[], metavar="FLOW[=FILE]",
                    help="this node serves FLOW, streaming the MJPEG FILE (repeatable)")
    ap.add_argument("--play", action="append", default=[], metavar="SERVER/FLOW",
                    help="client: activate this flow once its route exists (repeatable)")
    ap.add_argument("--metric", choices=["hops", "delay"], default="hops")
    ap.add_argument("--version", action="store_true", help="print the code version and exit")
    args = ap.parse_args()

    if args.version:
        print(code_version())
        return
    if not args.id:
        ap.error("--id is required")
    if args.config and args.bootstrap:
        ap.error("use --config (bootstrapper) or --bootstrap (other nodes), not both")

    bootstrapper = None
    if args.config:
        try:
            bootstrapper = Bootstrapper(args.config)
        except (OSError, ValueError, KeyError) as e:
            sys.exit(f"config file error: {e}")
        if args.id not in bootstrapper.nodes:
            sys.exit(f"{args.id} is not in {args.config}")

    log(args.id, f"starting, code version {code_version()} "
                 f"({pathlib.Path(__file__).resolve().parent})")
    node = Node(args.id, args.port, bootstrapper, args.metric)
    for item in args.serve:
        flow, _, name = item.partition("=")
        if not name:
            node.router.add_source(flow)          # announced only, no video
            continue
        # a path, or a name in media/ (next to ott.py when deployed, ../media in the repo)
        here = pathlib.Path(__file__).resolve().parent
        path = next((c for c in (pathlib.Path(name), here / "media" / name,
                                 here.parent / "media" / name) if c.exists()), pathlib.Path(name))
        try:
            node.add_video(flow, path)
        except (OSError, ValueError) as e:
            sys.exit(f"--serve {item}: {e}")
    for item in args.play:
        s, _, f = item.partition("/")
        if not f:
            ap.error("--play takes SERVER/FLOW")
        node.router.play(s, f)
    node.start(targets=[parse_addr(t, args.port) for t in args.connect],
               bootstrap_addr=parse_addr(args.bootstrap, DEFAULT_PORT) if args.bootstrap else None)

    try:
        for line in sys.stdin:
            cmd = line.strip()
            if cmd == "hello":
                node.broadcast({"type": "HELLO", "from": args.id, "reply": True})
            elif cmd == "peers":
                node.list_peers()
            elif cmd == "nodes":
                node.list_nodes()
            elif cmd == "routes":
                node.list_routes()
            elif cmd == "video":
                node.list_video()
            elif cmd.split()[:1] in (["play"], ["stop"]):
                parts = cmd.split()
                key = node.router.resolve(parts[1] if len(parts) > 1 else None)
                if key is None:
                    print("usage: play|stop SERVER/FLOW", flush=True)
                elif parts[0] == "play":
                    node.play(*key)
                else:
                    node.apply(node.router.stop(*key))
            elif cmd.split()[:1] == ["probe"]:
                parts = cmd.split()
                flow = parts[1].rpartition("/")[2] if len(parts) > 1 else None
                node.apply(node.router.new_pings(flow))
            elif cmd.split()[:1] == ["delay"]:
                parts = cmd.split()
                try:
                    node.set_link_delay(parts[1], float(parts[2]))
                except (IndexError, ValueError):
                    print("usage: delay NEIGHBOR MS (0 to remove)", flush=True)
            elif cmd == "quit":
                break
            elif cmd:
                print("commands: hello, peers, nodes, routes, video, play, stop, probe, delay, quit",
                      flush=True)
    except KeyboardInterrupt:
        pass
    node.leave()
    log(args.id, "exiting")


if __name__ == "__main__":
    main()