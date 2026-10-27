"""Nó overlay: escuta em TCP, liga-se a vizinhos, troca HELLO full-duplex."""
import socket
import threading
import time

from messages import recv_msg, send_msg


def log(node_id, text):
    print(f"[{time.strftime('%H:%M:%S')}] [{node_id}] {text}", flush=True)


class Peer:
    """Uma ligação TCP a um vizinho, com a sua thread de leitura."""

    def __init__(self, node, sock, addr):
        self.node, self.sock, self.addr = node, sock, addr
        self.peer_id = None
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
                self.node.handle(self, msg)
        except (ConnectionResetError, OSError):
            pass
        finally:
            self.node.remove_peer(self)

    def name(self):
        return f"{self.peer_id or '?'}@{self.addr[0]}"


class Node:
    def __init__(self, node_id, port):
        self.node_id, self.port = node_id, port
        self.peers = []
        self.lock = threading.Lock()

    # ---------- servidor ----------
    def listen(self):
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(("0.0.0.0", self.port))
        srv.listen()
        log(self.node_id, f"a escutar em 0.0.0.0:{self.port}")
        threading.Thread(target=self._accept_loop, args=(srv,), daemon=True).start()

    def _accept_loop(self, srv):
        while True:
            sock, addr = srv.accept()
            self._add_peer(sock, addr)

    # ---------- cliente ----------
    def connect(self, ip, port, retries=5):
        for i in range(1, retries + 1):
            try:
                sock = socket.create_connection((ip, port), timeout=3)
                sock.settimeout(None)
                peer = self._add_peer(sock, (ip, port))
                peer.send({"type": "HELLO", "from": self.node_id})
                return
            except OSError as e:
                log(self.node_id, f"connect {ip}:{port} falhou ({e}), tentativa {i}/{retries}")
                time.sleep(2)
        log(self.node_id, f"desisti de ligar a {ip}:{port}")

    # ---------- gestão de vizinhos ----------
    def _add_peer(self, sock, addr):
        peer = Peer(self, sock, addr)
        with self.lock:
            self.peers.append(peer)
        log(self.node_id, f"ligação aberta com {addr[0]}")
        peer.start()
        return peer

    def remove_peer(self, peer):
        with self.lock:
            if peer not in self.peers:
                return
            self.peers.remove(peer)
        try:
            peer.sock.close()
        except OSError:
            pass
        log(self.node_id, f"connection closed: {peer.name()}")

    def broadcast(self, msg):
        with self.lock:
            peers = list(self.peers)
        for p in peers:
            try:
                p.send(msg)
            except OSError:
                self.remove_peer(p)

    # ---------- mensagens ----------
    def handle(self, peer, msg):
        t = msg.get("type")
        if t == "HELLO":
            first = peer.peer_id is None
            peer.peer_id = msg.get("from")
            log(self.node_id, f"recebi HELLO de {peer.name()}")
            if first and not msg.get("reply"):
                peer.send({"type": "HELLO", "from": self.node_id, "reply": True})
        else:
            log(self.node_id, f"mensagem desconhecida de {peer.name()}: {msg}")

    def list_peers(self):
        with self.lock:
            names = [p.name() for p in self.peers]
        log(self.node_id, f"{len(names)} vizinho(s): {', '.join(names) or '-'}")
