"""Bootstrapper: conhece a topologia overlay a partir de um ficheiro JSON.

Formato do ficheiro (ver config/cenario1.json):
{
  "port": 5000,
  "nodes": {
    "S1": {"ip": "10.0.10.10", "neighbors": ["O1"]},
    "O1": {"ip": "10.0.11.10", "neighbors": ["S1", "C1", "C2"]},
    ...
  }
}
As ligações são tornadas simétricas: se A lista B, B fica também com A.
Os campos "bootstrapper", "serve" e "play" são lidos pelo topo.py (arranque dos nós).
"""
import json
import threading
import time


class Bootstrapper:
    def __init__(self, path):
        with open(path) as f:
            cfg = json.load(f)
        self.path = path
        self.default_port = cfg.get("port", 5000)
        self.nodes = cfg["nodes"]
        self.warnings = []
        # tornar as ligações simétricas
        for nid, info in self.nodes.items():
            for nb in info.get("neighbors", []):
                if nb not in self.nodes:
                    raise ValueError(f"{nid} tem vizinho desconhecido {nb!r} em {path}")
                other = self.nodes[nb].setdefault("neighbors", [])
                if nid not in other:
                    other.append(nid)
                    self.warnings.append(f"ligação {nb}-{nid} acrescentada para ser simétrica")
        self.registered = {}  # id -> (ip, hora do registo)
        self.lock = threading.Lock()

    def addr_of(self, nid):
        info = self.nodes[nid]
        return info["ip"], info.get("port", self.default_port)

    def neighbors_of(self, nid):
        result = []
        for nb in self.nodes[nid].get("neighbors", []):
            ip, port = self.addr_of(nb)
            result.append({"id": nb, "ip": ip, "port": port})
        return result

    def register(self, nid, src_ip):
        """Devolve a mensagem de resposta a um REGISTER."""
        if nid not in self.nodes:
            return {"type": "ERROR", "error": f"nó {nid!r} não existe em {self.path}"}
        with self.lock:
            self.registered[nid] = (src_ip, time.time())
        reply = {"type": "NEIGHBORS", "id": nid, "neighbors": self.neighbors_of(nid)}
        expected_ip = self.addr_of(nid)[0]
        if src_ip != expected_ip:
            reply["warning"] = (f"registaste-te a partir de {src_ip}, mas a configuração "
                                f"diz {expected_ip}; os vizinhos vão ligar-se a {expected_ip}")
        return reply

    def unregister(self, nid):
        with self.lock:
            return self.registered.pop(nid, None) is not None

    def summary(self):
        with self.lock:
            reg = dict(self.registered)
        lines = []
        now = time.time()
        for nid in self.nodes:
            ip, _ = self.addr_of(nid)
            nbs = ",".join(self.nodes[nid].get("neighbors", []))
            if nid in reg:
                state = f"registado há {now - reg[nid][1]:.0f}s"
            else:
                state = "não registado"
            lines.append(f"    {nid:4} {ip:15} vizinhos={nbs:15} {state}")
        return lines
