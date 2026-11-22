#!/usr/bin/env python3
"""Reads the overlay config for run_node.sh.

Usage:
    topo.py CONFIG id          this node's id (the config node owning one of the local IPs,
                               or the hostname if it is a config id); empty if none
    topo.py CONFIG args ID     ott.py arguments for node ID
    topo.py CONFIG boot        bootstrapper id
    topo.py CONFIG ip ID       node ID's IP in the config
    topo.py CONFIG port ID     node ID's TCP port

Fields used (besides ip/port/neighbors, which bootstrap.py reads):
    "bootstrapper": "S16"      node that reads the config (default: first node with "serve")
    "serve": {"F1": "a.mjpeg"} flows served by this node and their video (a list of flow
                               names announces them without video)
    "play":  ["S16/F1"]        flows this client activates at startup
"""
import json
import socket
import subprocess
import sys


def load(path):
    with open(path) as f:
        return json.load(f)


def bootstrapper(cfg):
    nodes = cfg["nodes"]
    if cfg.get("bootstrapper"):
        return cfg["bootstrapper"]
    return next((n for n, i in nodes.items() if i.get("serve")), next(iter(nodes)))


def local_ips():
    try:
        out = subprocess.run(["ip", "-o", "-4", "addr", "show"],
                             capture_output=True, text=True).stdout
    except OSError:
        return set()
    return {line.split()[3].split("/")[0] for line in out.splitlines() if len(line.split()) > 3}


def my_id(cfg):
    ips = local_ips()
    for nid, info in cfg["nodes"].items():
        if info["ip"] in ips:
            return nid
    host = socket.gethostname()
    return host if host in cfg["nodes"] else ""


def args_for(cfg, path, nid):
    nodes, default_port = cfg["nodes"], cfg.get("port", 5000)
    info = nodes[nid]
    args = []
    port = info.get("port", default_port)
    if port != 5000:                       # 5000 = ott.py's default port
        args += ["--port", str(port)]
    boot = bootstrapper(cfg)
    if nid == boot:
        args += ["--config", path]
    else:
        b = nodes[boot]
        args += ["--bootstrap", f"{b['ip']}:{b.get('port', default_port)}"]
    serve = info.get("serve", [])
    for flow in serve:
        args += ["--serve", f"{flow}={serve[flow]}" if isinstance(serve, dict) else flow]
    for item in info.get("play", []):
        args += ["--play", item]
    return " ".join(args)


def main():
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    path, cmd = sys.argv[1], sys.argv[2]
    cfg = load(path)
    if cmd == "id":
        print(my_id(cfg))
    elif cmd == "boot":
        print(bootstrapper(cfg))
    elif cmd == "ip" and len(sys.argv) > 3:
        print(cfg["nodes"][sys.argv[3]]["ip"])
    elif cmd == "port" and len(sys.argv) > 3:
        print(cfg["nodes"][sys.argv[3]].get("port", cfg.get("port", 5000)))
    elif cmd == "args" and len(sys.argv) > 3:
        if sys.argv[3] not in cfg["nodes"]:
            sys.exit(f"{sys.argv[3]} is not in {path}")
        print(args_for(cfg, path, sys.argv[3]))
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
