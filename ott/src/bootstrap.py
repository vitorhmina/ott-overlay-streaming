"""Bootstrapper: knows the whole overlay from a JSON config file.

File format (see config/cenario1.json):
{
  "port": 5000,
  "nodes": {
    "S1": {"ip": "10.0.10.10", "neighbors": ["O1"]},
    "O1": {"ip": "10.0.11.10", "neighbors": ["S1", "C1", "C2"]},
    ...
  }
}
Links are made symmetric: if A lists B, B also gets A.
The "bootstrapper", "serve" and "play" fields are read by topo.py (node startup).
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
        # make the links symmetric
        for nid, info in self.nodes.items():
            for nb in info.get("neighbors", []):
                if nb not in self.nodes:
                    raise ValueError(f"{nid} has unknown neighbor {nb!r} in {path}")
                other = self.nodes[nb].setdefault("neighbors", [])
                if nid not in other:
                    other.append(nid)
                    self.warnings.append(f"link {nb}-{nid} added to make it symmetric")
        self.registered = {}  # id -> (ip, registration time)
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

    def register(self, nid, src_ip, ips=None):
        """Return the reply to a REGISTER.

        ips: every IP of the node (sent in REGISTER). A node with several interfaces
        (e.g. a router) connects from the interface facing the bootstrapper, which need not
        be the configured one. It is only a problem if the configured IP is not the node's
        at all, because that is the IP its neighbors connect to.
        """
        if nid not in self.nodes:
            return {"type": "ERROR", "error": f"node {nid!r} is not in {self.path}"}
        with self.lock:
            self.registered[nid] = (src_ip, time.monotonic())
        reply = {"type": "NEIGHBORS", "id": nid, "neighbors": self.neighbors_of(nid)}
        expected_ip = self.addr_of(nid)[0]
        mine = set(ips or [src_ip])
        if expected_ip not in mine:
            reply["warning"] = (f"configured IP {expected_ip} is not one of this node's IPs "
                                f"({', '.join(sorted(mine))}); neighbors will not be able "
                                f"to connect to it")
        return reply

    def unregister(self, nid):
        with self.lock:
            return self.registered.pop(nid, None) is not None

    def summary(self):
        with self.lock:
            reg = dict(self.registered)
        lines = []
        now = time.monotonic()
        for nid in self.nodes:
            ip, _ = self.addr_of(nid)
            nbs = ",".join(self.nodes[nid].get("neighbors", []))
            if nid in reg:
                state = f"registered {now - reg[nid][1]:.0f}s ago"
            else:
                state = "not registered"
            lines.append(f"    {nid:4} {ip:15} neighbors={nbs:15} {state}")
        return lines
