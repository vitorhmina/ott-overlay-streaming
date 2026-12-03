"""Routing: servers flood periodic announcements, clients activate the reverse path.

  ANNOUNCE   {server, flow, seq, metric, delay, path}  flooded every ANNOUNCE_INTERVAL
  ACTIVATE   {server, flow}  sent to the origin hop by hop, repeated while active
  DEACTIVATE {server, flow}  same path, stops the flow
  PING       {server, flow, seq, ts, path, delay}  follows the active routes only

Each node keeps every neighbor's last announcement; the best one (with hysteresis) is the
origin, and the next best takes over when it is lost. Methods return (target, message,
exclude) actions for the Node to send; target "*" means every neighbor but 'exclude'.
"""
import threading
import time

ANNOUNCE_INTERVAL = 5.0
PING_INTERVAL = 20.0
ROUTE_TIMEOUT = 3 * ANNOUNCE_INTERVAL   # candidate not announced for this long -> expires


class Cand:
    """A neighbor's announcement, valued as the better of its current and previous rounds.

    A longer path often arrives first in a round, so the latest message alone makes routes flap.
    """
    def __init__(self, cur, seq, before, key):
        self.cur, self.seq, self.before = cur, seq, before    # (hops, delay, path) each
        best = cur if before is None or key(*cur[:2]) <= key(*before[:2]) else before
        self.hops, self.delay, self.path = best
        self.ts = time.monotonic()


class Route:
    def __init__(self, server, flow):
        self.server, self.flow = server, flow
        self.source = False      # this node is the flow's server
        self.seq = -1            # highest seq seen
        self.cands = {}          # neighbor -> Cand
        self.origin = None
        self.dests = set()
        self.local = False       # this node plays the flow
        self.fwd_seq, self.fwd_key = -1, None
        self.last_ping = -1                # highest PING seq handled
        self.ping_seq = int(time.time())   # time-based so it survives restarts

    @property
    def active(self):
        return bool(self.dests) or self.local


class Router:
    def __init__(self, node_id, log, metric="hops"):
        self.id, self.log, self.metric = node_id, log, metric
        self.routes = {}         # (server, flow) -> Route
        self.want = set()        # flows this node wants to play (even before a route exists)
        self.seq = int(time.time())   # time-based start so it survives restarts
        self.lock = threading.RLock()

    # ---------- helpers ----------
    def _key(self, c):
        return self._order(c.hops, c.delay)

    def _order(self, hops, delay):
        return (hops, delay) if self.metric == "hops" else (delay, hops)

    def _worth(self, b, c):
        """Is switching from the current candidate c to b worth it? (hysteresis)"""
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
            c = r.cands[new]
            self.log(f"route {name}: origin {old or '-'} -> {new} "
                     f"({c.hops} hops, {c.delay:.1f} ms)")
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
            return []
        key = (server, flow)
        with self.lock:
            r = self.routes.get(key)
            if r is None:
                r = self.routes[key] = Route(server, flow)
                self.log(f"new route announced: {server}/{flow}")
            prev = r.cands.get(frm)
            if prev and m["seq"] < prev.seq:
                return []
            r.seq = max(r.seq, m["seq"])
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
                acts += self._activity(r, was)   # origin may still be None: _reselect activates it
            acts += self._reselect(r)
            # forward once per seq, and again only if a better path shows up in that round
            rnd = {n: c for n, c in r.cands.items() if c.seq == r.seq}
            if rnd:
                nb = min(rnd, key=lambda n: self._key(rnd[n]))
                c, k = rnd[nb], self._key(rnd[nb])
                if r.fwd_seq != r.seq or k < r.fwd_key:
                    r.fwd_seq, r.fwd_key = r.seq, k
                    acts.append(("*", {"type": "ANNOUNCE", "from": self.id, "server": server,
                                       "flow": flow, "seq": r.seq, "metric": c.hops,
                                       "delay": round(c.delay, 2), "path": c.path + [self.id]}, nb))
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
        """Expire old candidates and delete inactive routes with no path."""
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
        """Re-send ACTIVATE to the origin of every active route (periodic refresh)."""
        with self.lock:
            return [(r.origin, self._msg("ACTIVATE", r), None)
                    for r in self.routes.values()
                    if r.active and not r.source and r.origin is not None]

    # ---------- local client ----------
    def resolve(self, text):
        """'S1/F1' -> (S1, F1); with no argument, only if there is a single remote route."""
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
                return []                                  # loop or duplicate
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
