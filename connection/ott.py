#!/usr/bin/env python3
"""OTT overlay node.   Usage:
    ott.py --id O1
    ott.py --id O2 --connect 10.0.0.10 --connect 10.0.1.11:5000
"""
import argparse
import hashlib
import logging
import pathlib
import sys

from node import Node, DEFAULT_PORT


def code_version():
    """Hash of every .py next to this file: identical on all nodes = same code."""
    h = hashlib.md5()
    for p in sorted(pathlib.Path(__file__).resolve().parent.glob("*.py")):
        h.update(p.read_bytes())
    return h.hexdigest()[:8]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", action="store_true", help="print code version and exit")
    ap.add_argument("--id", help="node name, e.g. O1")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--connect", action="append", default=[],
                    help="neighbour host[:port] (repeatable)")
    args = ap.parse_args()
    if args.version:
        print(code_version())
        return
    if not args.id:
        ap.error("--id is required")

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-7s [%(name)s] %(message)s",
        datefmt="%H:%M:%S",
    )
    node = Node(args.id, args.port)
    node.log.info("starting, code version %s (%s)", code_version(),
                  pathlib.Path(__file__).resolve().parent)
    node.start()

    for target in args.connect:
        host, _, port = target.partition(":")
        node.connect(host, int(port) if port else DEFAULT_PORT)

    print("commands: hello | peers | quit")
    try:
        for line in sys.stdin:
            cmd = line.strip()
            if cmd == "hello":
                node.broadcast({"type": "HELLO", "from": node.node_id, "reply": True})
            elif cmd == "peers":
                print(node.list_peers())
            elif cmd == "quit":
                break
    except KeyboardInterrupt:
        pass
    node.log.info("shutting down")


if __name__ == "__main__":
    main()
