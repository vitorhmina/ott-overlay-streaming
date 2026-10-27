#!/usr/bin/env python3
"""Ponto de entrada do nó OTT.

Uso: python3 ott.py --id O1 --connect 10.0.10.10 [--connect IP ...] [--port 5000]
Comandos no terminal: hello, peers, quit
"""
import argparse
import hashlib
import pathlib
import sys
import threading

from node import Node, log


def code_version():
    h = hashlib.md5()
    for p in sorted(pathlib.Path(__file__).resolve().parent.glob("*.py")):
        h.update(p.read_bytes())
    return h.hexdigest()[:8]


def main():
    ap = argparse.ArgumentParser(description="Nó overlay OTT")
    ap.add_argument("--id", help="nome do nó (S1, O1, C1, ...)")
    ap.add_argument("--port", type=int, default=5000)
    ap.add_argument("--connect", action="append", default=[], metavar="IP[:PORT]",
                    help="vizinho a que me ligo (pode repetir-se)")
    ap.add_argument("--version", action="store_true", help="mostra a versão e sai")
    args = ap.parse_args()

    if args.version:
        print(code_version())
        return
    if not args.id:
        ap.error("--id é obrigatório")

    log(args.id, f"a arrancar, code version {code_version()} ({pathlib.Path(__file__).resolve().parent})")
    node = Node(args.id, args.port)
    node.listen()
    for target in args.connect:
        ip, _, port = target.partition(":")
        threading.Thread(target=node.connect, args=(ip, int(port or args.port)),
                         daemon=True).start()

    try:
        for line in sys.stdin:
            cmd = line.strip()
            if cmd == "hello":
                node.broadcast({"type": "HELLO", "from": args.id, "reply": True})
            elif cmd == "peers":
                node.list_peers()
            elif cmd == "quit":
                break
            elif cmd:
                print("comandos: hello, peers, quit", flush=True)
    except KeyboardInterrupt:
        pass
    log(args.id, "a sair")


if __name__ == "__main__":
    main()
