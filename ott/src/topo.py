#!/usr/bin/env python3
"""Lê o ficheiro de configuração do overlay para o run_node.sh.

Uso:
    topo.py CONFIG id          id deste nó (o nó da config com um dos IPs locais,
                               ou o hostname se for um id da config); vazio se nenhum
    topo.py CONFIG args ID     argumentos do ott.py para o nó ID
    topo.py CONFIG boot        id do bootstrapper
    topo.py CONFIG ip ID       IP do nó ID na config

Campos usados (além de ip/port/neighbors, lidos pelo bootstrap.py):
    "bootstrapper": "S16"            nó que lê a config (omissão: 1.º nó com "serve")
    "serve": ["F1", "F2"]            fluxos servidos por este nó
    "play":  ["S16/F1"]              fluxos que este cliente ativa ao arrancar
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
    if port != 5000:                       # 5000 = porta por omissão do ott.py
        args += ["--port", str(port)]
    boot = bootstrapper(cfg)
    if nid == boot:
        args += ["--config", path]
    else:
        b = nodes[boot]
        args += ["--bootstrap", f"{b['ip']}:{b.get('port', default_port)}"]
    for flow in info.get("serve", []):
        args += ["--serve", flow]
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
    elif cmd == "args" and len(sys.argv) > 3:
        if sys.argv[3] not in cfg["nodes"]:
            sys.exit(f"{sys.argv[3]} não existe em {path}")
        print(args_for(cfg, path, sys.argv[3]))
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
