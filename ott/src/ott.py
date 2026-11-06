#!/usr/bin/env python3
"""Ponto de entrada do nó OTT.

Bootstrapper (lê a topologia do ficheiro):
    python3 ott.py --id S1 --config config/cenario1.json
Outros nós (pedem os vizinhos ao bootstrapper):
    python3 ott.py --id O1 --bootstrap 10.0.10.10
Modo manual (sem bootstrapper):
    python3 ott.py --id O1 --connect 10.0.10.10 [--connect IP ...]

Comandos no terminal: hello, peers, nodes (só no bootstrapper), quit
"""
import argparse
import hashlib
import pathlib
import sys

from bootstrap import Bootstrapper
from node import Node, log


def code_version():
    h = hashlib.md5()
    for p in sorted(pathlib.Path(__file__).resolve().parent.glob("*.py")):
        h.update(p.read_bytes())
    return h.hexdigest()[:8]


def parse_addr(text, default_port):
    ip, _, port = text.partition(":")
    return ip, int(port or default_port)


def main():
    ap = argparse.ArgumentParser(description="Nó overlay OTT")
    ap.add_argument("--id", help="nome do nó (S1, O1, C1, ...)")
    ap.add_argument("--port", type=int, default=5000)
    ap.add_argument("--config", metavar="FICHEIRO",
                    help="este nó é o bootstrapper e lê a topologia deste ficheiro")
    ap.add_argument("--bootstrap", metavar="IP[:PORT]",
                    help="endereço do bootstrapper a quem pedir os vizinhos")
    ap.add_argument("--connect", action="append", default=[], metavar="IP[:PORT]",
                    help="modo manual: vizinho a que me ligo (pode repetir-se)")
    ap.add_argument("--version", action="store_true", help="mostra a versão e sai")
    args = ap.parse_args()

    if args.version:
        print(code_version())
        return
    if not args.id:
        ap.error("--id é obrigatório")
    if args.config and args.bootstrap:
        ap.error("usa --config (sou o bootstrapper) ou --bootstrap (não sou), não os dois")

    bootstrapper = None
    if args.config:
        try:
            bootstrapper = Bootstrapper(args.config)
        except (OSError, ValueError, KeyError) as e:
            sys.exit(f"erro no ficheiro de configuração: {e}")
        if args.id not in bootstrapper.nodes:
            sys.exit(f"{args.id} não existe em {args.config}")

    log(args.id, f"a arrancar, code version {code_version()} "
                 f"({pathlib.Path(__file__).resolve().parent})")
    node = Node(args.id, args.port, bootstrapper)
    node.start(targets=[parse_addr(t, args.port) for t in args.connect],
               bootstrap_addr=parse_addr(args.bootstrap, 5000) if args.bootstrap else None)

    try:
        for line in sys.stdin:
            cmd = line.strip()
            if cmd == "hello":
                node.broadcast({"type": "HELLO", "from": args.id, "reply": True})
            elif cmd == "peers":
                node.list_peers()
            elif cmd == "nodes":
                node.list_nodes()
            elif cmd == "quit":
                break
            elif cmd:
                print("comandos: hello, peers, nodes, quit", flush=True)
    except KeyboardInterrupt:
        pass
    node.leave()
    log(args.id, "a sair")


if __name__ == "__main__":
    main()
