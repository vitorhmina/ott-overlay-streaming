"""Routing: the servers announce their flows and the clients activate the path back.

Messages:
  ANNOUNCE   {server, flow, seq, metric, delay, path}  sent by the servers every 5 s
  ACTIVATE   {server, flow}  sent to the origin, hop by hop up to the server
  DEACTIVATE {server, flow}  same path, stops the flow
  PING       {server, flow, seq, ts, path, delay}  follows the active routes only

Each node keeps the last announcement of every neighbor (its candidates). The best one is
the origin of the route, and if the origin is lost the next best takes over.

The Router does no network I/O: its methods return a list of (target, message, exclude)
for the Node to send, where target "*" means every neighbor except 'exclude'. This way
the logic can be tested without a network.
"""
import threading
import time

ANNOUNCE_INTERVAL = 5.0
PING_INTERVAL = 20.0
ROUTE_TIMEOUT = 3 * ANNOUNCE_INTERVAL   # a candidate not announced for this long expires


class Cand:
    """A neighbor's announcement. It is valued as the better of the current and previous
    rounds, because a longer path often arrives first in a round and using only the latest
    message made the routes flap.
    """
    def __init__(self, cur, seq, before, key):
        self.cur, self.seq, self.before = cur, seq, before    # each is (hops, delay, path)
        best = cur if before is None or key(*cur[:2]) <= key(*before[:2]) else before
        self.hops, self.delay, self.path = best
        self.ts = time.monotonic()


class Route:
    def __init__(self, server, flow):
        self.server, self.flow = server, flow
        self.source = False      # this node is the flow's server
        self.seq = -1            # highest seq seen
        self.cands = {}          # candidates, by neighbor
        self.origin = None
        self.dests = set()
        self.local = False       # this node plays the flow
        self.fwd = None          # last announcement passed on: (seq, origin, hops, delay)
        self.last_ping = -1                # highest PING seq handled
        self.ping_seq = int(time.time())   # time-based so it survives restarts

    @property
    def active(self):
        return bool(self.dests) or self.local


class Router:
    def __init__(self, node_id, log, metric="hops"):
        self.id, self.log, self.metric = node_id, log, metric
        self.routes = {}         # routes, by (server, flow)
        self.want = set()        # flows this node wants to play (even before a route exists)
        self.seq = int(time.time())   # time-based start so it survives restarts
        self.lock = threading.RLock()

    # ---------- helpers ----------
    def _key(self, c):
        return self._order(c.hops, c.delay)

    def _order(self, hops, delay):
        return (hops, delay) if self.metric == "hops" else (delay, hops)

    def _worth(self, b, c):
        """Is switching from the current candidate c to b worth it?

        A similar path is not enough (it must be 20% and 1 ms better), otherwise small
        changes in the measured delay would keep moving the route.
        """
        if self.metric == "hops":
            return b.hops < c.hops or (b.hops == c.hops and b.delay < c.delay * 0.8 - 1)
        return b.delay < c.delay * 0.8 - 1

    def _msg(self, kind, r):
        return {"type": kind, "from": self.id, "server": r.server, "flow": r.flow}

    def _activity(self, r, was):
        """Actions when a route switches between inactive and active."""
        if r.active == was:
            return []
        name = f"{r.server}/{r.flow}"
        self.log(f"route {name} {'ACTIVATED' if r.active else 'deactivated'}")
        if r.source or r.origin is None:
            return []
        return [(r.origin, self._msg("ACTIVATE" if r.active else "DEACTIVATE", r), None)]

    def _reselect(self, r):
        """Drop expired candidates and choose the origin again; if it changes, move the
        activation from the old origin to the new one."""
        now = time.monotonic()
        for nb in [n for n, c in r.cands.items() if now - c.ts > ROUTE_TIMEOUT]:
            del r.cands[nb]
        best = min(r.cands, key=lambda n: self._key(r.cands[n]), default=None)
        old, new = r.origin, best
        if old in r.cands and best is not None and not self._worth(r.cands[best], r.cands[old]):
            new = old
        if new == old:
            return []
        r.origin = new
        name = f"{r.server}/{r.flow}"
        if new:
            c, o = r.cands[new], r.cands.get(old)
            why = "" if not old else (f"; {old} had {o.hops} hops, {o.delay:.1f} ms" if o
                                      else f"; {old} expired")
            self.log(f"route {name}: origin {old or '-'} -> {new} "
                     f"({c.hops} hops, {c.delay:.1f} ms{why})")
        else:
            self.log(f"route {name}: lost origin {old}, no path")
        acts = []
        if r.active:
            if new:
                acts.append((new, self._msg("ACTIVATE", r), None))
            if old:
                acts.append((old, self._msg("DEACTIVATE", r), None))
        return acts

    # ---------- server ----------
    def add_source(self, flow):
        with self.lock:
            r = self.routes.setdefault((self.id, flow), Route(self.id, flow))
            r.source = True

    def announce_sources(self):
        with self.lock:
            self.seq += 1
            return [("*", {"type": "ANNOUNCE", "from": self.id, "server": self.id,
                           "flow": r.flow, "seq": self.seq, "metric": 0, "delay": 0.0,
                           "path": [self.id]}, None)
                    for r in self.routes.values() if r.source]

    # ---------- incoming messages ----------
    def on_announce(self, frm, m, link_ms):
        server, flow, path = m["server"], m["flow"], m["path"]
        if server == self.id or self.id in path:
            return []                                    # our own flow, or a loop
        key = (server, flow)
        with self.lock:
            r = self.routes.get(key)
            if r is None:
                r = self.routes[key] = Route(server, flow)
                self.log(f"new route announced: {server}/{flow}")
            prev = r.cands.get(frm)
            if prev and m["seq"] < prev.seq:
                return []                                # older than what we have
            r.seq = max(r.seq, m["seq"])
            # add the link to this neighbor to the path's cost
            cur, before = (m["metric"] + 1, m["delay"] + link_ms, path), None
            if prev and m["seq"] == prev.seq:            # same round: keep its best message
                if self._order(*prev.cur[:2]) <= self._order(*cur[:2]):
                    cur = prev.cur
                before = prev.before
            elif prev:                                   # new round: remember the last one
                before = prev.cur
            r.cands[frm] = Cand(cur, m["seq"], before, self._order)
            acts = []
            if key in self.want and not r.local:
                was = r.active
                r.local = True
                acts += self._activity(r, was)   # if there is no origin yet, _reselect activates it
            acts += self._reselect(r)
            # Pass on only the path this node uses (its origin's), once per round and again
            # if it changes. Passing on other paths let two neighbors choose each other at the
            # same time, which made a loop for one round.
            c = r.cands.get(r.origin)
            if c is not None and c.seq == r.seq:
                fwd = (r.seq, r.origin, c.hops, round(c.delay, 1))
                if fwd != r.fwd:
                    r.fwd = fwd
                    acts.append(("*", {"type": "ANNOUNCE", "from": self.id, "server": server,
                                       "flow": flow, "seq": r.seq, "metric": c.hops,
                                       "delay": round(c.delay, 2), "path": c.path + [self.id]},
                                 r.origin))
            return acts

    def on_activate(self, frm, server, flow):
        with self.lock:
            r = self.routes.get((server, flow))
            if r is None:
                self.log(f"ACTIVATE from {frm} for unknown flow {server}/{flow}")
                return []
            was = r.active
            r.dests.add(frm)
            return self._activity(r, was)

    def on_deactivate(self, frm, server, flow):
        with self.lock:
            r = self.routes.get((server, flow))
            if r is None:
                return []
            was = r.active
            r.dests.discard(frm)
            return self._activity(r, was)

    def on_peer_lost(self, pid):
        acts = []
        with self.lock:
            for r in self.routes.values():
                was = r.active
                r.dests.discard(pid)
                acts += self._activity(r, was)
                if r.cands.pop(pid, None) is not None or r.origin == pid:
                    acts += self._reselect(r)
        return acts

    def tick(self):
        """Runs every second: expires old candidates and deletes inactive routes with no path."""
        acts = []
        with self.lock:
            for key, r in list(self.routes.items()):
                if r.source:
                    continue
                acts += self._reselect(r)
                if not r.cands and not r.active:
                    del self.routes[key]
                    self.log(f"route {key[0]}/{key[1]} expired")
        return acts

    def refresh_activations(self):
        """Re-send ACTIVATE to the origin of every active route. Activations are soft state:
        if one is lost, or the origin restarted, the next refresh fixes it."""
        with self.lock:
            return [(r.origin, self._msg("ACTIVATE", r), None)
                    for r in self.routes.values()
                    if r.active and not r.source and r.origin is not None]

    # ---------- local client ----------
    def resolve(self, text):
        """Turns 'S1/F1' into (S1, F1). With no argument, picks the only remote route, if
        there is just one."""
        with self.lock:
            if text and "/" in text:
                s, _, f = text.partition("/")
                return s, f
            remote = [k for k, r in self.routes.items() if not r.source]
            return remote[0] if len(remote) == 1 else None

    def play(self, server, flow):
        key = (server, flow)
        with self.lock:
            self.want.add(key)
            r = self.routes.get(key)
            if r is None:
                self.log(f"{server}/{flow} not announced yet; will activate when it is")
                return []
            was = r.active
            r.local = True
            return self._activity(r, was)

    def stop(self, server, flow):
        key = (server, flow)
        with self.lock:
            self.want.discard(key)
            r = self.routes.get(key)
            if r is None:
                return []
            was = r.active
            r.local = False
            return self._activity(r, was)

    # ---------- queries ----------
    def destinations(self, server, flow):
        """Neighbors to forward the flow's data to."""
        with self.lock:
            r = self.routes.get((server, flow))
            return set(r.dests) if r and r.active else set()

    def playing(self, server, flow):
        """Does this node play the flow itself?"""
        with self.lock:
            r = self.routes.get((server, flow))
            return bool(r and r.local)

    def table(self):
        with self.lock:
            lines = []
            for (s, f), r in sorted(self.routes.items()):
                if r.source:
                    org, met = "-", "0 hops"
                else:
                    c = r.cands.get(r.origin)
                    org = r.origin or "-"
                    met = f"{c.hops} hops/{c.delay:.1f}ms" if c else "no path"
                dest = sorted(r.dests) + (["(local)"] if r.local else [])
                alt = ",".join(sorted(n for n in r.cands if n != r.origin)) or "-"
                lines.append(f"    {s}/{f:6} origin={org:5} metric={met:16} "
                             f"dests={','.join(dest) or '-':14} "
                             f"state={'active' if r.active else 'inactive':8} alternatives={alt}")
            return lines

    # ---------- PING ----------
    def new_pings(self, flow=None):
        """Server: one PING per flow with active destinations (or only for 'flow')."""
        acts = []
        with self.lock:
            for r in self.routes.values():
                if not r.source or (flow and r.flow != flow):
                    continue
                name = f"{r.server}/{r.flow}"
                if not r.dests:
                    if flow:
                        self.log(f"{name}: no active destinations, PING not sent")
                    continue
                r.ping_seq += 1
                msg = {"type": "PING", "from": self.id, "server": r.server, "flow": r.flow,
                       "seq": r.ping_seq, "ts": time.time(), "path": [self.id], "delay": 0.0}
                self.log(f"PING {name} #{r.ping_seq} sent to {','.join(sorted(r.dests))}")
                acts += [(d, msg, None) for d in sorted(r.dests)]
        return acts

    def on_ping(self, frm, m, link_ms):
        server, flow, path = m["server"], m["flow"], m["path"]
        name = f"{server}/{flow}"
        with self.lock:
            r = self.routes.get((server, flow))
            if r is None:
                self.log(f"PING from {frm} for unknown flow {name}")
                return []
            if self.id in path or m["seq"] <= r.last_ping:
                return []                                  # a loop or a duplicate
            r.last_ping = m["seq"]
            path = path + [self.id]
            delay = m["delay"] + link_ms
            route = ">".join(path)
            note = "" if frm == r.origin else f" (note: came from {frm}, current origin is {r.origin})"
            if r.local:
                elapsed = (time.time() - m["ts"]) * 1000
                self.log(f"PING {name} #{m['seq']} ARRIVED: {route} "
                         f"({len(path) - 1} hops, {delay:.1f} ms summed, "
                         f"{elapsed:.1f} ms measured){note}")
            else:
                self.log(f"PING {name} #{m['seq']} via {route}{note}")
            out = dict(m, **{"from": self.id, "path": path, "delay": round(delay, 2)})
            return [(d, out, None) for d in sorted(r.dests)]
