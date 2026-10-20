"""Overlay node: simultaneously a TCP server and client (full-duplex)."""
import logging
import socket
import threading
import time

from messages import send_msg, recv_msg

DEFAULT_PORT = 5000


class Peer:
    """One TCP connection to a neighbour. Sends are serialised by a lock."""

    def __init__(self, sock, addr):
        self.sock = sock
        self.addr = addr          # (ip, port) of the remote end
        self.node_id = None       # learned from HELLO
        self._lock = threading.Lock()

    def send(self, msg):
        with self._lock:
            send_msg(self.sock, msg)

    def close(self):
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.sock.close()

    def __str__(self):
        return f"{self.node_id or '?'}@{self.addr[0]}:{self.addr[1]}"


class Node:
    def __init__(self, node_id, port=DEFAULT_PORT):
        self.node_id = node_id
        self.port = port
        self.log = logging.getLogger(node_id)
        self.peers = []
        self._peers_lock = threading.Lock()
        self._server = None

    # ---- listening side -------------------------------------------------
    def start(self):
        self._server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._server.bind(("0.0.0.0", self.port))   # not 127.0.0.1!
        self._server.listen()
        self.log.info("listening on port %d", self.port)
        threading.Thread(target=self._accept_loop, daemon=True).start()

    def _accept_loop(self):
        while True:
            try:
                sock, addr = self._server.accept()
            except OSError:
                return  # server socket closed
            self.log.info("incoming connection from %s:%d", *addr)
            self._add_peer(Peer(sock, addr))

    # ---- connecting side ------------------------------------------------
    def connect(self, host, port=DEFAULT_PORT, retries=5, delay=1.0):
        for attempt in range(1, retries + 1):
            try:
                sock = socket.create_connection((host, port), timeout=5)
                sock.settimeout(None)
                break
            except OSError as e:
                self.log.warning("connect to %s:%d failed (%s), attempt %d/%d",
                                 host, port, e, attempt, retries)
                time.sleep(delay)
        else:
            return None
        peer = Peer(sock, (host, port))
        self._add_peer(peer)
        peer.send({"type": "HELLO", "from": self.node_id, "reply": False})
        return peer

    # ---- shared ---------------------------------------------------------
    def _add_peer(self, peer):
        with self._peers_lock:
            self.peers.append(peer)
        threading.Thread(target=self._reader, args=(peer,), daemon=True).start()

    def _remove_peer(self, peer):
        with self._peers_lock:
            if peer in self.peers:
                self.peers.remove(peer)
        peer.close()

    def _reader(self, peer):
        try:
            while True:
                self._handle(peer, recv_msg(peer.sock))
        except (ConnectionError, OSError):
            self.log.info("connection closed: %s", peer)
        except Exception:
            self.log.exception("error on connection %s", peer)
        finally:
            self._remove_peer(peer)

    def _handle(self, peer, msg):
        mtype = msg.get("type")
        if mtype == "HELLO":
            peer.node_id = msg.get("from")
            self.log.info("received HELLO from %s", peer)
            if not msg.get("reply"):
                peer.send({"type": "HELLO", "from": self.node_id, "reply": True})
        else:
            self.log.warning("unknown message type %r from %s", mtype, peer)

    def broadcast(self, msg):
        with self._peers_lock:
            peers = list(self.peers)
        for p in peers:
            try:
                p.send(msg)
            except OSError:
                self._remove_peer(p)

    def list_peers(self):
        with self._peers_lock:
            return [str(p) for p in self.peers]
