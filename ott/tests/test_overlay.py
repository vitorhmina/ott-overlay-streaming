"""Tests for the routing protocol on whole overlays, using the configs in ott/config.

One Router per node, with the messages delivered in memory instead of over TCP, so the
tests check what the nodes agree on together: loop-free shortest paths, one copy of a flow
per link, failover and the delay metric.
"""
import collections
import json
import pathlib

import pytest

from routing import Router

CONFIGS = pathlib.Path(__file__).resolve().parent.parent / "config"
MAIN = CONFIGS / "underlay_topology_config.json"


class Overlay:
    def __init__(self, path, metric="hops", link_ms=5.0):
        cfg = json.loads(pathlib.Path(path).read_text())
        self.nodes = cfg["nodes"]
        self.links = {frozenset((n, nb)) for n, info in self.nodes.items()
                      for nb in info.get("neighbors", [])}
        self.delay = collections.defaultdict(lambda: link_ms)
        self.alive = set(self.nodes)
        self.routers = {n: Router(n, lambda t: None, metric) for n in self.nodes}
        self.flows = []
        for n, info in self.nodes.items():
            for flow in info.get("serve", {}):
                self.routers[n].add_source(flow)
                self.flows.append((n, flow))

    def neighbors(self, n):
        return sorted(nb for nb in self.alive if nb != n and frozenset((n, nb)) in self.links)

    def deliver(self, frm, acts):
        queue = collections.deque((frm, a) for a in acts)
        while queue:
            src, (target, msg, exclude) = queue.popleft()
            if target == "*":
                targets = [t for t in self.neighbors(src) if t != exclude]
            else:
                targets = [target] if target in self.neighbors(src) else []
            for t in targets:
                r, link = self.routers[t], self.delay[frozenset((src, t))]
                kind = msg["type"]
                if kind == "ANNOUNCE":
                    out = r.on_announce(src, msg, link)
                elif kind == "ACTIVATE":
                    out = r.on_activate(src, msg["server"], msg["flow"])
                elif kind == "DEACTIVATE":
                    out = r.on_deactivate(src, msg["server"], msg["flow"])
                else:
                    out = r.on_ping(src, msg, link)
                queue.extend((t, a) for a in out)

    def settle(self, rounds=3):
        """A few announcement rounds, each followed by the activation refresh."""
        for _ in range(rounds):
            for s in {s for s, _ in self.flows}:
                if s in self.alive:
                    self.deliver(s, self.routers[s].announce_sources())
            for n in sorted(self.alive):
                self.deliver(n, self.routers[n].refresh_activations())

    def play(self, client, name):
        self.deliver(client, self.routers[client].play(*name.split("/")))

    def stop(self, client, name):
        self.deliver(client, self.routers[client].stop(*name.split("/")))

    def kill(self, node):
        self.alive.discard(node)
        for nb in self.neighbors(node):
            self.deliver(nb, self.routers[nb].on_peer_lost(node))

    def set_delay(self, a, b, ms):
        self.delay[frozenset((a, b))] = ms

    def path(self, client, server, flow):
        """Follow the origins from the client back to the server."""
        path, n = [client], client
        while n != server:
            n = self.routers[n].routes[(server, flow)].origin
            assert n is not None, f"no route at {path[-1]}"
            assert n not in path, f"loop: {path + [n]}"
            path.append(n)
        return path[::-1]

    def hops(self, a, b):
        """Shortest hop count, by breadth-first search."""
        seen, queue = {a: 0}, collections.deque([a])
        while queue:
            n = queue.popleft()
            for nb in self.neighbors(n):
                if nb not in seen:
                    seen[nb] = seen[n] + 1
                    queue.append(nb)
        return seen[b]

    def send_frame(self, server, flow):
        """How many copies of one packet each node receives, following the destinations."""
        got, links, queue = collections.Counter(), collections.Counter(), [server]
        while queue:
            n = queue.pop()
            for d in self.routers[n].destinations(server, flow):
                got[d] += 1
                links[frozenset((n, d))] += 1
                if got[d] == 1:
                    queue.append(d)
        return got, links


def clients(overlay):
    return [n for n in overlay.nodes if n.startswith("C")]


@pytest.mark.parametrize("config", sorted(CONFIGS.glob("*.json")), ids=lambda p: p.stem)
def test_every_node_gets_a_loop_free_shortest_path(config):
    o = Overlay(config)
    o.settle()
    for server, flow in o.flows:
        for n in o.nodes:
            if n != server:
                assert len(o.path(n, server, flow)) - 1 == o.hops(n, server)


def test_a_flow_crosses_each_link_once():
    o = Overlay(MAIN)
    o.settle()
    o.play("C21", "S1/F1")
    o.play("C19", "S1/F1")
    assert o.path("C21", "S1", "F1") == ["S1", "O10", "O8", "O7", "C21"]
    # C19 has two shortest paths with equal delays here, so only the tree is checked
    on_paths = set(o.path("C21", "S1", "F1") + o.path("C19", "S1", "F1")) - {"S1"}
    got, links = o.send_frame("S1", "F1")
    assert set(links.values()) == {1}
    assert set(got.values()) == {1}
    assert set(got) == on_paths


def test_stopping_a_client_prunes_its_branch():
    o = Overlay(MAIN)
    o.settle()
    o.play("C21", "S1/F1")
    o.play("C19", "S1/F1")
    o.stop("C19", "S1/F1")
    got, _ = o.send_frame("S1", "F1")
    assert set(got) == {"O10", "O8", "O7", "C21"}
    o.stop("C21", "S1/F1")
    assert o.send_frame("S1", "F1")[0] == {}


def test_flows_that_nobody_plays_are_not_sent():
    o = Overlay(MAIN)
    o.settle()
    for server, flow in o.flows:
        assert o.send_frame(server, flow)[0] == {}


def test_failover_when_a_node_on_the_path_dies():
    o = Overlay(MAIN)
    o.settle()
    o.play("C21", "S1/F1")
    o.kill("O8")
    path = o.path("C21", "S1", "F1")
    assert path[-3:] == ["O6", "O7", "C21"] and "O8" not in path
    got, links = o.send_frame("S1", "F1")
    assert got["C21"] == 1 and set(links.values()) == {1}
    o.settle()
    assert o.path("C21", "S1", "F1") == path


def test_failover_releases_the_old_branch():
    o = Overlay(MAIN)
    o.settle()
    o.play("C21", "S1/F1")
    o.kill("O8")
    assert "O8" not in o.routers["O10"].destinations("S1", "F1")


def test_delay_metric_moves_off_a_slow_link():
    o = Overlay(MAIN, metric="delay")
    o.settle()
    assert o.path("C21", "S1", "F1")[2:4] == ["O8", "O7"]
    o.set_delay("O8", "O7", 80.0)
    o.settle()
    assert o.routers["O7"].routes[("S1", "F1")].origin == "O6"


def test_hops_metric_ignores_a_slow_link():
    o = Overlay(MAIN, metric="hops")
    o.settle()
    o.set_delay("O8", "O7", 80.0)
    o.settle()
    assert o.routers["O7"].routes[("S1", "F1")].origin == "O8"
