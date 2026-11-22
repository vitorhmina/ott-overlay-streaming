"""Nó overlay: escuta em TCP, liga-se a vizinhos, troca HELLO full-duplex.

Construção do overlay (duas estratégias):
  * manual:       --connect IP ... indica diretamente os vizinhos;
  * bootstrapper: --bootstrap IP envia REGISTER ao bootstrapper, que responde
                  NEIGHBORS com a lista de vizinhos lida do ficheiro de configuração.
                  Para cada par de vizinhos só um lado inicia a ligação: o de id maior.
                  Ao sair (quit), o nó envia LEAVE aos vizinhos e ao bootstrapper.

Heartbeat: a cada HEARTBEAT_INTERVAL envia HEARTBEAT a todos os vizinhos, que
respondem com HEARTBEAT_ACK; um vizinho de quem nada se recebe há DEAD_AFTER
segundos é dado como morto e removido. O ACK serve também para medir o RTT.
(A mensagem PING fica reservada para o teste de percursos da etapa 3.)
Só se envia HEARTBEAT/ANNOUNCE/PING a ligações já identificadas (HELLO recebido),
para nunca escrever numa ligação curta de REGISTER/LEAVE.
Rotas (etapa 2) e PING (etapa 3): ver routing.py. O Node só transporta as
mensagens e executa as ações que o Router decide.
Religação: os vizinhos a que este nó deve ligar-se são religados
automaticamente quando a ligação cai e o vizinho volta.
"""
import os
import socket
import threading
import time

from messages import recv_msg, send_msg
from routing import ANNOUNCE_INTERVAL, PING_INTERVAL, Router
from topo import local_ips

# mensagens que só um vizinho envia: identificam a ligação mesmo antes do HELLO chegar
NEIGHBOR_MSGS = {"HEARTBEAT", "HEARTBEAT_ACK", "ANNOUNCE", "PING", "ACTIVATE", "DEACTIVATE"}

DEFAULT_PORT = 5000
HEARTBEAT_INTERVAL = 2.0  # segundos entre HEARTBEATs
DEAD_AFTER = 6.0          # sem notícias há este tempo -> vizinho morto
RECONNECT_EVERY = 3.0     # intervalo entre tentativas de religação / registo


def log(node_id, text):
    print(f"[{time.strftime('%H:%M:%S')}] [{node_id}] {text}", flush=True)


class Peer:
    """Uma ligação TCP a um vizinho, com a sua thread de leitura."""

    def __init__(self, node, sock, addr, target=None):
        self.node, self.sock, self.addr = node, sock, addr
        self.target = target          # (ip, port) se fui eu que liguei
        self.peer_id = None
        self.transient = False        # ligação curta de REGISTER/LEAVE (não é vizinho)
        self.last_seen = time.time()  # última mensagem recebida
        self.rtt_ms = None            # medido com HEARTBEAT/HEARTBEAT_ACK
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
                self.last_seen = time.time()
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
        self.bootstrapper = bootstrapper  # objeto Bootstrapper se este nó o for
        self.bootstrap_addr = None        # (ip, port) do bootstrapper, se usado
        self.peers = []
        self.targets = []                 # (ip, port) a que devo estar sempre ligado
        self.expected = {}                # id -> (ip, port): vizinhos segundo o bootstrapper
        self.lock = threading.Lock()
        self.router = Router(node_id, lambda t: log(node_id, t), metric)

    def start(self, targets=(), bootstrap_addr=None):
        self.targets = list(targets)
        self._listen()
        threading.Thread(target=self._heartbeat_loop, daemon=True).start()
        threading.Thread(target=self._reconnect_loop, daemon=True).start()
        threading.Thread(target=self._route_loop, daemon=True).start()
        if self.bootstrapper:
            # sou o bootstrapper: os meus vizinhos vêm diretamente do ficheiro
            for w in self.bootstrapper.warnings:
                log(self.node_id, f"config: {w}")
            self.bootstrapper.register(self.node_id, self.bootstrapper.addr_of(self.node_id)[0])
            self._set_neighbors(self.bootstrapper.neighbors_of(self.node_id))
        elif bootstrap_addr:
            self.bootstrap_addr = bootstrap_addr
            threading.Thread(target=self._register_loop, daemon=True).start()

    # ---------- servidor ----------
    def _listen(self):
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(("0.0.0.0", self.port))
        srv.listen()
        role = " (bootstrapper)" if self.bootstrapper else ""
        log(self.node_id, f"a escutar em 0.0.0.0:{self.port}{role}")
        threading.Thread(target=self._accept_loop, args=(srv,), daemon=True).start()

    def _accept_loop(self, srv):
        while True:
            sock, addr = srv.accept()
            self._add_peer(sock, addr)

    # ---------- registo no bootstrapper ----------
    def _register_loop(self):
        """Envia REGISTER ao bootstrapper até obter a lista de vizinhos."""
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
                    log(self.node_id, f"bootstrapper {ip}:{port} indisponível ({e}), "
                                      f"vou tentando a cada {RECONNECT_EVERY:.0f}s")
                last_err = str(e)
                time.sleep(RECONNECT_EVERY)
                continue
            if reply and reply.get("type") == "ERROR":
                log(self.node_id, f"registo recusado: {reply.get('error')}; a terminar")
                os._exit(1)
            if not reply or reply.get("type") != "NEIGHBORS":
                time.sleep(RECONNECT_EVERY)
                continue
            if reply.get("warning"):
                log(self.node_id, f"aviso do bootstrapper: {reply['warning']}")
            log(self.node_id, f"registado no bootstrapper {ip}:{port}")
            self._set_neighbors(reply["neighbors"])
            return

    def _set_neighbors(self, neighbors):
        """Guarda os vizinhos e decide a quem me ligo: só aos de id menor que o meu."""
        self.expected = {n["id"]: (n["ip"], n["port"]) for n in neighbors}
        mine = [n for n in neighbors if n["id"] < self.node_id]
        theirs = [n["id"] for n in neighbors if n["id"] > self.node_id]
        desc = ", ".join(f"{n['id']}({n['ip']})" for n in neighbors) or "-"
        log(self.node_id, f"vizinhos: {desc}")
        if mine:
            log(self.node_id, f"eu ligo-me a: {', '.join(n['id'] for n in mine)}")
        if theirs:
            log(self.node_id, f"à espera que se liguem a mim: {', '.join(theirs)}")
        with self.lock:
            for n in mine:
                t = (n["ip"], n["port"])
                if t not in self.targets:
                    self.targets.append(t)

    def leave(self):
        """Saída limpa: avisa vizinhos e bootstrapper."""
        self.broadcast({"type": "LEAVE", "from": self.node_id})
        if self.bootstrap_addr:
            try:
                with socket.create_connection(self.bootstrap_addr, timeout=2) as s:
                    send_msg(s, {"type": "LEAVE", "from": self.node_id})
            except OSError:
                pass

    # ---------- cliente ----------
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
        peer.send({"type": "HELLO", "from": self.node_id})
        return None

    def _reconnect_loop(self):
        """Mantém-se ligado a todos os targets; só regista mudanças de estado."""
        failing = {}
        while True:
            with self.lock:
                targets = list(self.targets)
            for target in targets:
                if self._connected_to(target):
                    continue
                err = self._try_connect(target)
                if err and failing.get(target) != err:
                    log(self.node_id, f"não consigo ligar a {target[0]}:{target[1]} ({err}), "
                                      f"vou tentando a cada {RECONNECT_EVERY:.0f}s")
                failing[target] = err
            time.sleep(RECONNECT_EVERY)

    # ---------- heartbeat ----------
    def _heartbeat_loop(self):
        while True:
            time.sleep(HEARTBEAT_INTERVAL)
            now = time.time()
            with self.lock:
                peers = [p for p in self.peers if not p.transient]
            for p in peers:
                if now - p.last_seen > DEAD_AFTER:
                    self.remove_peer(p, f"timeout ({DEAD_AFTER:.0f}s sem resposta)")
                    continue
                if p.peer_id is None:
                    continue              # ainda sem HELLO: pode ser uma ligação de REGISTER
                try:
                    p.send({"type": "HEARTBEAT", "from": self.node_id, "ts": now})
                except OSError:
                    self.remove_peer(p, "erro ao enviar")

    # ---------- rotas ----------
    def _route_loop(self):
        last = last_ping = 0.0
        while True:
            time.sleep(1.0)
            self.apply(self.router.tick())
            now = time.time()
            if now - last >= ANNOUNCE_INTERVAL:
                last = now
                self.apply(self.router.announce_sources())
                self.apply(self.router.refresh_activations())
            if now - last_ping >= PING_INTERVAL:
                last_ping = now
                self.apply(self.router.new_pings())

    def apply(self, actions):
        """Executa as ações (alvo, mensagem, excluir) devolvidas pelo Router."""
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
            self.remove_peer(peer, "erro ao enviar")

    def list_routes(self):
        log(self.node_id, "tabela de rotas:")
        for line in self.router.table() or ["    (vazia)"]:
            print(line, flush=True)

    # ---------- gestão de vizinhos ----------
    def _add_peer(self, sock, addr, target=None):
        peer = Peer(self, sock, addr, target)
        with self.lock:
            self.peers.append(peer)
        if target:
            log(self.node_id, f"ligação aberta com {addr[0]}")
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
                self.remove_peer(p, "erro ao enviar")

    # ---------- mensagens ----------
    def handle(self, peer, msg):
        t = msg.get("type")
        if peer.peer_id is None and t in NEIGHBOR_MSGS:
            peer.peer_id = msg.get("from")
        if t == "HELLO":
            first = peer.peer_id is None
            peer.peer_id = msg.get("from")
            log(self.node_id, f"recebi HELLO de {peer.name()}")
            if first and not msg.get("reply"):
                peer.send({"type": "HELLO", "from": self.node_id, "reply": True})
        elif t == "HEARTBEAT":
            peer.send({"type": "HEARTBEAT_ACK", "from": self.node_id, "ts": msg["ts"]})
        elif t == "HEARTBEAT_ACK":
            peer.rtt_ms = (time.time() - msg["ts"]) * 1000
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
                peer.send({"type": "ERROR", "error": f"{self.node_id} não é o bootstrapper"})
                return
            reply = self.bootstrapper.register(msg.get("id"), peer.addr[0], msg.get("ips"))
            peer.send(reply)
            if reply["type"] == "NEIGHBORS":
                nbs = ", ".join(n["id"] for n in reply["neighbors"]) or "-"
                log(self.node_id, f"REGISTER de {msg.get('id')}@{peer.addr[0]} -> vizinhos: {nbs}")
                if reply.get("warning"):
                    log(self.node_id, f"aviso para {msg.get('id')}: {reply['warning']}")
            else:
                log(self.node_id, f"REGISTER recusado de {peer.addr[0]}: {reply['error']}")
        elif t == "LEAVE":
            if peer.peer_id is None:
                # ligação curta para o bootstrapper
                peer.transient = True
                if self.bootstrapper and self.bootstrapper.unregister(msg.get("from")):
                    log(self.node_id, f"LEAVE de {msg.get('from')}: removido do registo")
            else:
                self.remove_peer(peer, "saiu (LEAVE)")
        elif t == "ERROR":
            log(self.node_id, f"erro de {peer.name()}: {msg.get('error')}")
        else:
            log(self.node_id, f"mensagem desconhecida de {peer.name()}: {msg}")

    def list_peers(self):
        with self.lock:
            peers = [p for p in self.peers if not p.transient]
        log(self.node_id, f"{len(peers)} vizinho(s) ligado(s):")
        now = time.time()
        for p in peers:
            rtt = f"{p.rtt_ms:.1f} ms" if p.rtt_ms is not None else "?"
            print(f"    {p.name():22} rtt={rtt:10} visto há {now - p.last_seen:.1f}s", flush=True)
        if self.expected:
            connected = {p.peer_id for p in peers}
            missing = [nid for nid in self.expected if nid not in connected]
            if missing:
                print(f"    em falta: {', '.join(missing)}", flush=True)

    def list_nodes(self):
        if not self.bootstrapper:
            log(self.node_id, "só o bootstrapper conhece todos os nós")
            return
        log(self.node_id, f"nós em {self.bootstrapper.path}:")
        for line in self.bootstrapper.summary():
            print(line, flush=True)