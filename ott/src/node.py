"""Overlay node: listens on TCP, connects to its neighbors, exchanges full-duplex HELLO.

Overlay construction (two strategies):
  * manual:       --connect IP ... gives the neighbors directly;
  * bootstrapper: --bootstrap IP sends REGISTER to the bootstrapper, which replies with
                  NEIGHBORS, the neighbor list read from its config file.
                  For each pair of neighbors only one side opens the link: the higher id.
                  On a clean exit (quit) the node sends LEAVE to its neighbors and the bootstrapper.

Heartbeat: every HEARTBEAT_INTERVAL a HEARTBEAT goes to each neighbor, which answers with
HEARTBEAT_ACK (also used to measure RTT). A neighbor silent for DEAD_AFTER seconds is dropped.
HEARTBEAT/ANNOUNCE/PING are only sent to identified links (HELLO received), so they never
reach a short-lived REGISTER/LEAVE connection.
Links this node opened are reopened automatically when they drop and the neighbor returns.
Routes (stage 2) and PING (stage 3) live in routing.py; the Node only carries the messages
and executes the actions the Router returns.

Video (stage 4, see video.py): data travels over UDP on port+1. Servers stream each served
flow while its route has destinations; every node forwards the packets to its route's
destinations, and nodes that play the flow rebuild the frames, log fps/losses/delay and pass
the frames to local viewers (player.py), which connect to 127.0.0.1 on port+2.
"""
import os
import socket
import struct
import sys
import threading
import time

import video
from messages import recv_msg, send_msg
from routing import ANNOUNCE_INTERVAL, PING_INTERVAL, Router
from topo import local_ips

# messages only a neighbor sends: they identify the link even before its HELLO arrives
NEIGHBOR_MSGS = {"HEARTBEAT", "HEARTBEAT_ACK", "ANNOUNCE", "PING", "ACTIVATE", "DEACTIVATE"}

DEFAULT_PORT = 5000
HEARTBEAT_INTERVAL = 2.0  # seconds between HEARTBEATs
DEAD_AFTER = 6.0          # silent for this long -> neighbor is dead
RECONNECT_EVERY = 3.0     # seconds between reconnect / register attempts
VIDEO_REPORT = 5.0        # seconds between video statistics lines
FRAME_LEN = struct.Struct("!I")   # frame length prefix on the viewer connection


_print_lock = threading.Lock()


def out(text):
    """Print one line; a single write under a lock, so threads never mix lines."""
    with _print_lock:
        sys.stdout.write(text + "\n")
        sys.stdout.flush()


def log(node_id, text):
    out(f"[{time.strftime('%H:%M:%S')}] [{node_id}] {text}")


class Peer:
    """A TCP link to a neighbor, with its own reader thread."""

    def __init__(self, node, sock, addr, target=None):
        self.node, self.sock, self.addr = node, sock, addr
        self.target = target          # (ip, port) if this node opened the link
        self.peer_id = None
        self.transient = False        # short REGISTER/LEAVE connection, not a neighbor
        self.last_seen = time.monotonic()  # last message received
        self.rtt_ms = None            # measured with HEARTBEAT/HEARTBEAT_ACK
        self.data_port = None         # neighbor's UDP video port (sent in HELLO)
        self.lock = threading.Lock()

    def send(self, msg):
        with self.lock:
            send_msg(self.sock, msg)

    def start(self):
        threading.Thread(target=self._reader, daemon=True).start()

    def _reader(self):
        try:
            while True:
                msg = recv_msg(self.sock)
                if msg is None:
                    break
                self.last_seen = time.monotonic()
                self.node.handle(self, msg)
        except (ConnectionResetError, OSError, ValueError):
            pass
        finally:
            self.node.remove_peer(self, "connection closed")

    def name(self):
        return f"{self.peer_id or '?'}@{self.addr[0]}"


class Node:
    def __init__(self, node_id, port, bootstrapper=None, metric="hops"):
        self.node_id, self.port = node_id, port
        self.bootstrapper = bootstrapper  # Bootstrapper object if this node is the bootstrapper
        self.bootstrap_addr = None        # (ip, port) of the bootstrapper, if used
        self.peers = []
        self.targets = []                 # (ip, port) this node must stay connected to
        self.expected = {}                # id -> (ip, port): neighbors given by the bootstrapper
        self.lock = threading.Lock()
        self.router = Router(node_id, lambda t: log(node_id, t), metric)
        self.data_port, self.viewer_port = port + 1, port + 2
        self.videos = {}                  # served flow -> list of JPEG frames
        self.udp = None
        self.rebuild = {}                 # "S/F" -> video.Reassembler
        self.stats = {}                   # "S/F" -> statistics of the current report
        self.viewers = {}                 # "S/F" -> sockets of local viewers
        self.watch_only = set()           # (server, flow) activated by a viewer, not by 'play'
        self.counters = {}                # "S/F" -> {"rx": packets, "fwd": packets, "played": frames}
        self.last_report = time.monotonic()

    def add_video(self, flow, path):
        """Serve FLOW, streaming the MJPEG file at path."""
        self.router.add_source(flow)
        self.videos[flow] = video.read_mjpeg(path)

    def start(self, targets=(), bootstrap_addr=None):
        self.targets = list(targets)
        self._listen()
        self._start_video()
        threading.Thread(target=self._heartbeat_loop, daemon=True).start()
        threading.Thread(target=self._reconnect_loop, daemon=True).start()
        threading.Thread(target=self._route_loop, daemon=True).start()
        if self.bootstrapper:
            # this node is the bootstrapper: its neighbors come straight from the config
            for w in self.bootstrapper.warnings:
                log(self.node_id, f"config: {w}")
            self.bootstrapper.register(self.node_id, self.bootstrapper.addr_of(self.node_id)[0])
            self._set_neighbors(self.bootstrapper.neighbors_of(self.node_id))
        elif bootstrap_addr:
            self.bootstrap_addr = bootstrap_addr
            threading.Thread(target=self._register_loop, daemon=True).start()

    # ---------- server side ----------
    def _listen(self):
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(("0.0.0.0", self.port))
        srv.listen()
        role = " (bootstrapper)" if self.bootstrapper else ""
        log(self.node_id, f"listening on 0.0.0.0:{self.port}{role}")
        threading.Thread(target=self._accept_loop, args=(srv,), daemon=True).start()

    def _accept_loop(self, srv):
        while True:
            sock, addr = srv.accept()
            self._add_peer(sock, addr)

    # ---------- bootstrapper registration ----------
    def _register_loop(self):
        """Send REGISTER to the bootstrapper until it returns the neighbor list."""
        ip, port = self.bootstrap_addr
        last_err = None
        while True:
            try:
                with socket.create_connection((ip, port), timeout=3) as s:
                    send_msg(s, {"type": "REGISTER", "id": self.node_id, "port": self.port,
                                 "ips": sorted(local_ips())})
                    reply = recv_msg(s)
            except OSError as e:
                if str(e) != last_err:
                    log(self.node_id, f"bootstrapper {ip}:{port} unavailable ({e}), "
                                      f"retrying every {RECONNECT_EVERY:.0f}s")
                last_err = str(e)
                time.sleep(RECONNECT_EVERY)
                continue
            if reply and reply.get("type") == "ERROR":
                log(self.node_id, f"registration refused: {reply.get('error')}; exiting")
                os._exit(1)
            if not reply or reply.get("type") != "NEIGHBORS":
                time.sleep(RECONNECT_EVERY)
                continue
            if reply.get("warning"):
                log(self.node_id, f"bootstrapper warning: {reply['warning']}")
            log(self.node_id, f"registered with bootstrapper {ip}:{port}")
            self._set_neighbors(reply["neighbors"])
            return

    def _set_neighbors(self, neighbors):
        """Store the neighbors; this node opens the links to those with a lower id."""
        self.expected = {n["id"]: (n["ip"], n["port"]) for n in neighbors}
        mine = [n for n in neighbors if n["id"] < self.node_id]
        theirs = [n["id"] for n in neighbors if n["id"] > self.node_id]
        desc = ", ".join(f"{n['id']}({n['ip']})" for n in neighbors) or "-"
        log(self.node_id, f"neighbors: {desc}")
        if mine:
            log(self.node_id, f"connecting to: {', '.join(n['id'] for n in mine)}")
        if theirs:
            log(self.node_id, f"waiting for: {', '.join(theirs)}")
        with self.lock:
            for n in mine:
                t = (n["ip"], n["port"])
                if t not in self.targets:
                    self.targets.append(t)

    def leave(self):
        """Clean exit: tell the neighbors and the bootstrapper."""
        self.broadcast({"type": "LEAVE", "from": self.node_id})
        if self.bootstrap_addr:
            try:
                with socket.create_connection(self.bootstrap_addr, timeout=2) as s:
                    send_msg(s, {"type": "LEAVE", "from": self.node_id})
            except OSError:
                pass

    # ---------- client side ----------
    def _connected_to(self, target):
        with self.lock:
            return any(p.target == target for p in self.peers)

    def _try_connect(self, target):
        ip, port = target
        try:
            sock = socket.create_connection((ip, port), timeout=3)
        except OSError as e:
            return str(e)
        sock.settimeout(None)
        peer = self._add_peer(sock, (ip, port), target)
        peer.send({"type": "HELLO", "from": self.node_id, "data_port": self.data_port})
        return None

    def _reconnect_loop(self):
        """Stay connected to every target; only log when an error changes."""
        failing = {}
        while True:
            with self.lock:
                targets = list(self.targets)
            for target in targets:
                if self._connected_to(target):
                    continue
                err = self._try_connect(target)
                if err and failing.get(target) != err:
                    log(self.node_id, f"cannot connect to {target[0]}:{target[1]} ({err}), "
                                      f"retrying every {RECONNECT_EVERY:.0f}s")
                failing[target] = err
            time.sleep(RECONNECT_EVERY)

    # ---------- heartbeat ----------
    def _heartbeat_loop(self):
        while True:
            time.sleep(HEARTBEAT_INTERVAL)
            now = time.monotonic()            # never jumps, unlike the wall clock (WSL resyncs it)
            with self.lock:
                peers = [p for p in self.peers if not p.transient]
            for p in peers:
                if now - p.last_seen > DEAD_AFTER:
                    self.remove_peer(p, f"timeout ({DEAD_AFTER:.0f}s without reply)")
                    continue
                if p.peer_id is None:
                    continue              # no HELLO yet: may be a REGISTER connection
                try:
                    p.send({"type": "HEARTBEAT", "from": self.node_id, "ts": now})
                except OSError:
                    self.remove_peer(p, "send error")

    # ---------- routes ----------
    def _route_loop(self):
        last = last_ping = 0.0
        while True:
            time.sleep(1.0)
            self.apply(self.router.tick())
            now = time.monotonic()
            if now - last >= ANNOUNCE_INTERVAL:
                last = now
                self.apply(self.router.announce_sources())
                self.apply(self.router.refresh_activations())
            if now - last_ping >= PING_INTERVAL:
                last_ping = now
                self.apply(self.router.new_pings())
            self._video_report(now)

    def apply(self, actions):
        """Execute the (target, message, exclude) actions returned by the Router."""
        for target, msg, exclude in actions:
            if target == "*":
                self.broadcast(msg, exclude)
            else:
                self.send_to(target, msg)

    def send_to(self, node_id, msg):
        with self.lock:
            peer = next((p for p in self.peers if p.peer_id == node_id and not p.transient), None)
        if peer is None:
            return
        try:
            peer.send(msg)
        except OSError:
            self.remove_peer(peer, "send error")

    def list_routes(self):
        log(self.node_id, "route table:")
        for line in self.router.table() or ["    (empty)"]:
            out(line)

    # ---------- neighbor management ----------
    def _add_peer(self, sock, addr, target=None):
        peer = Peer(self, sock, addr, target)
        with self.lock:
            self.peers.append(peer)
        if target:
            log(self.node_id, f"connected to {addr[0]}")
        peer.start()
        return peer

    def remove_peer(self, peer, reason):
        with self.lock:
            if peer not in self.peers:
                return
            self.peers.remove(peer)
        try:
            peer.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            peer.sock.close()
        except OSError:
            pass
        if not peer.transient:
            log(self.node_id, f"{reason}: {peer.name()}")
            if peer.peer_id:
                with self.lock:
                    still = any(p.peer_id == peer.peer_id for p in self.peers)
                if not still:
                    self.apply(self.router.on_peer_lost(peer.peer_id))

    def broadcast(self, msg, exclude=None):
        with self.lock:
            peers = [p for p in self.peers
                     if not p.transient and p.peer_id is not None and p.peer_id != exclude]
        for p in peers:
            try:
                p.send(msg)
            except OSError:
                self.remove_peer(p, "send error")

    # ---------- incoming messages ----------
    def handle(self, peer, msg):
        t = msg.get("type")
        if peer.peer_id is None and t in NEIGHBOR_MSGS:
            peer.peer_id = msg.get("from")
        if t == "HELLO":
            first = peer.peer_id is None
            peer.peer_id = msg.get("from")
            peer.data_port = msg.get("data_port", peer.data_port)
            log(self.node_id, f"HELLO from {peer.name()}")
            if first and not msg.get("reply"):
                peer.send({"type": "HELLO", "from": self.node_id, "reply": True,
                           "data_port": self.data_port})
        elif t == "HEARTBEAT":
            peer.send({"type": "HEARTBEAT_ACK", "from": self.node_id, "ts": msg["ts"]})
        elif t == "HEARTBEAT_ACK":
            peer.rtt_ms = (time.monotonic() - msg["ts"]) * 1000   # our own ts, echoed
        elif t == "ANNOUNCE":
            link_ms = peer.rtt_ms / 2 if peer.rtt_ms is not None else 1.0
            self.apply(self.router.on_announce(msg["from"], msg, link_ms))
        elif t == "PING":
            link_ms = peer.rtt_ms / 2 if peer.rtt_ms is not None else 1.0
            self.apply(self.router.on_ping(msg["from"], msg, link_ms))
        elif t == "ACTIVATE":
            self.apply(self.router.on_activate(msg["from"], msg["server"], msg["flow"]))
        elif t == "DEACTIVATE":
            self.apply(self.router.on_deactivate(msg["from"], msg["server"], msg["flow"]))
        elif t == "REGISTER":
            peer.transient = True
            if not self.bootstrapper:
                peer.send({"type": "ERROR", "error": f"{self.node_id} is not the bootstrapper"})
                return
            reply = self.bootstrapper.register(msg.get("id"), peer.addr[0], msg.get("ips"))
            peer.send(reply)
            if reply["type"] == "NEIGHBORS":
                nbs = ", ".join(n["id"] for n in reply["neighbors"]) or "-"
                log(self.node_id, f"REGISTER from {msg.get('id')}@{peer.addr[0]} -> neighbors: {nbs}")
                if reply.get("warning"):
                    log(self.node_id, f"warning for {msg.get('id')}: {reply['warning']}")
            else:
                log(self.node_id, f"REGISTER refused from {peer.addr[0]}: {reply['error']}")
        elif t == "LEAVE":
            if peer.peer_id is None:
                # short connection to the bootstrapper
                peer.transient = True
                if self.bootstrapper and self.bootstrapper.unregister(msg.get("from")):
                    log(self.node_id, f"LEAVE from {msg.get('from')}: unregistered")
            else:
                self.remove_peer(peer, "left (LEAVE)")
        elif t == "ERROR":
            log(self.node_id, f"error from {peer.name()}: {msg.get('error')}")
        else:
            log(self.node_id, f"unknown message from {peer.name()}: {msg}")

    def list_peers(self):
        with self.lock:
            peers = [p for p in self.peers if not p.transient]
        log(self.node_id, f"{len(peers)} neighbor(s) connected:")
        now = time.monotonic()
        for p in peers:
            rtt = f"{p.rtt_ms:.1f} ms" if p.rtt_ms is not None else "?"
            out(f"    {p.name():22} rtt={rtt:10} seen {now - p.last_seen:.1f}s ago")
        if self.expected:
            connected = {p.peer_id for p in peers}
            missing = [nid for nid in self.expected if nid not in connected]
            if missing:
                out(f"    missing: {', '.join(missing)}")

    def list_nodes(self):
        if not self.bootstrapper:
            log(self.node_id, "only the bootstrapper knows every node")
            return
        log(self.node_id, f"nodes in {self.bootstrapper.path}:")
        for line in self.bootstrapper.summary():
            out(line)

    # ---------- video (stage 4) ----------
    def _start_video(self):
        self.udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.udp.bind(("0.0.0.0", self.data_port))
        threading.Thread(target=self._data_loop, daemon=True).start()
        for flow in self.videos:
            threading.Thread(target=self._stream, args=(flow,), daemon=True).start()
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(("127.0.0.1", self.viewer_port))
        srv.listen()
        threading.Thread(target=self._viewer_accept, args=(srv,), daemon=True).start()
        served = ", ".join(f"{f} ({len(v)} frames)" for f, v in self.videos.items())
        log(self.node_id, f"video: UDP {self.data_port}, viewers on 127.0.0.1:{self.viewer_port}"
                          + (f", serving {served}" if served else ""))

    def _stream(self, flow):
        """Server: play the file in a loop, sending each frame to the route's destinations.

        A frame's packets are spread over half the frame interval instead of sent in one
        burst, so rate-limited links (1-2 Mbit/s in the underlay) queue rather than drop them.
        """
        frames, name = self.videos[flow], f"{self.node_id}/{flow}"
        n, start = 0, time.monotonic()            # frame counter: runs even with no viewers (live)
        while True:
            dests = self.router.destinations(self.node_id, flow)
            if dests:
                pkts = list(video.packets(name, n % 2**32, frames[n % len(frames)], time.time()))
                gap = 0.5 / video.FPS / len(pkts)
                for i, pkt in enumerate(pkts):
                    for d in sorted(dests):
                        self._send_data(d, [pkt])
                    if i < len(pkts) - 1:
                        time.sleep(gap)
                self._count(name, "fwd", len(pkts) * len(dests))
            n += 1
            wait = start + n / video.FPS - time.monotonic()
            if wait < -1.0:                       # paused for a while: carry on, no catch-up burst
                start, wait = time.monotonic() - n / video.FPS, 0.0
            time.sleep(max(0.0, wait))

    def _send_data(self, dest, pkts):
        with self.lock:
            peer = next((p for p in self.peers if p.peer_id == dest and not p.transient), None)
        if peer is None or peer.data_port is None:
            return
        for pkt in pkts:
            try:
                self.udp.sendto(pkt, (peer.addr[0], peer.data_port))
            except OSError:
                return

    def _data_loop(self):
        """Forward every packet along the route; rebuild frames of flows played here."""
        while True:
            try:
                pkt, _ = self.udp.recvfrom(65535)
                name, frame_no, part, parts, ts, ttl, payload = video.parse(pkt)
            except (OSError, ValueError, UnicodeDecodeError):
                continue
            server, _, flow = name.partition("/")
            self._count(name, "rx")
            dests = self.router.destinations(server, flow) if ttl > 1 else set()
            if dests:
                fwd = video.with_ttl(pkt, ttl - 1)
                for d in sorted(dests):
                    self._send_data(d, [fwd])
                self._count(name, "fwd", len(dests))
            if self.router.playing(server, flow):
                self._flow_stats(name)["packets"] += 1
                jpeg = self.rebuild.setdefault(name, video.Reassembler()).add(
                    frame_no, part, parts, payload)
                if jpeg is not None:
                    self._got_frame(name, frame_no, ts, jpeg)

    def _flow_stats(self, name):
        return self.stats.setdefault(name, {"frames": 0, "lost": 0, "delay": 0.0, "packets": 0,
                                            "last": None, "live": False, "since": 0.0})

    def _got_frame(self, name, frame_no, ts, jpeg):
        st = self._flow_stats(name)
        if not st["frames"]:
            st["since"] = time.monotonic()        # first frame of this report
        if st["last"] is not None and 0 < frame_no - st["last"] < 1000:
            st["lost"] += frame_no - st["last"] - 1
        st["last"] = frame_no
        st["frames"] += 1
        self._count(name, "played")
        st["delay"] += (time.time() - ts) * 1000
        with self.lock:
            conns = list(self.viewers.get(name, ()))
        for c in conns:
            try:
                c.sendall(FRAME_LEN.pack(len(jpeg)) + jpeg)
            except OSError:
                self._drop_viewer(name, c)

    def _count(self, name, what, n=1):
        c = self.counters.setdefault(name, {"rx": 0, "fwd": 0, "played": 0})
        c[what] += n

    def list_video(self):
        log(self.node_id, "video packets per flow (since start):")
        for name, c in sorted(self.counters.items()):
            out(f"    {name:8} received={c['rx']:<8} forwarded={c['fwd']:<8} frames played={c['played']}")
        if not self.counters:
            out("    (none)")

    def _video_report(self, now):
        """Every VIDEO_REPORT seconds, log the reception statistics of each played flow."""
        span = now - self.last_report
        if span < VIDEO_REPORT:
            return
        self.last_report = now
        for name, st in list(self.stats.items()):
            if st["frames"]:
                fps = st["frames"] / max(now - st["since"], 1 / video.FPS)
                log(self.node_id, f"VIDEO {name}: {st['frames']} frames ({fps:.1f} fps), "
                                  f"{st['lost']} lost, delay {st['delay'] / st['frames']:.1f} ms")
                st["live"] = True
            elif st["packets"]:
                log(self.node_id, f"VIDEO {name}: {st['packets']} packets but no complete frame "
                                  f"in {span:.0f}s (packets lost on the way: a link too slow?)")
                st["live"] = True
            elif st["live"]:
                log(self.node_id, f"VIDEO {name}: no frames for {span:.0f}s")
                st["live"] = False
            st["frames"], st["lost"], st["delay"], st["packets"] = 0, 0, 0.0, 0

    # ---------- local viewers (player.py) ----------
    def _viewer_accept(self, srv):
        while True:
            conn, _ = srv.accept()
            threading.Thread(target=self._viewer, args=(conn,), daemon=True).start()

    def _viewer(self, conn):
        """One local viewer: WATCH {server, flow}, then frames until it disconnects."""
        try:
            msg = recv_msg(conn)
        except (OSError, ValueError):
            msg = None
        if not msg or msg.get("type") != "WATCH" or "/" not in str(msg.get("flow")):
            conn.close()
            return
        name = msg["flow"]
        key = tuple(name.split("/", 1))
        conn.settimeout(1.0)                      # a stuck viewer must not block the data path
        with self.lock:
            self.viewers.setdefault(name, set()).add(conn)
        if key not in self.router.want:
            self.watch_only.add(key)
            self.apply(self.router.play(*key))
        log(self.node_id, f"viewer opened for {name}")
        while True:                               # wait until the viewer closes
            try:
                if not conn.recv(1):
                    break
            except socket.timeout:
                continue
            except OSError:
                break
        self._drop_viewer(name, conn)

    def _drop_viewer(self, name, conn):
        with self.lock:
            conns = self.viewers.get(name, set())
            if conn not in conns:
                return
            conns.discard(conn)
            last = not conns
        try:
            conn.close()
        except OSError:
            pass
        log(self.node_id, f"viewer closed for {name}")
        key = tuple(name.split("/", 1))
        if last and key in self.watch_only:
            self.watch_only.discard(key)
            self.apply(self.router.stop(*key))
