"""Etapa 2, estratégia 1: rotas por iniciativa do servidor (anúncios periódicos).

Protocolo (mensagens JSON sobre as ligações TCP já existentes entre vizinhos):
  ANNOUNCE   {server, flow, seq, metric, delay, path, from}
             inundação controlada. O servidor emite uma por fluxo a cada
             ANNOUNCE_INTERVAL com seq crescente. metric = saltos desde o servidor,
             delay = atraso acumulado (ms, soma de RTT/2 medidos nas ligações),
             path = nós atravessados (evita ciclos: descarta-se se contiver o meu id).
  ACTIVATE   {server, flow, from}  cliente -> origem, salto a salto (percurso inverso);
             repetido a cada ANNOUNCE_INTERVAL enquanto a rota está ativa (estado
             "soft": uma ativação perdida recupera-se sozinha; no recetor é idempotente)
  DEACTIVATE {server, flow, from}  idem, para parar de receber

Tabela de rotas (uma entrada por (servidor, fluxo)):
  Fluxo, Origem (vizinho a montante), Métrica, Destinos (vizinhos a jusante que
  pediram o fluxo, + "(local)" se este nó é cliente), Estado (ativa se há destinos).

Cada nó guarda o último anúncio recebido de CADA vizinho (candidatos). A origem é o
melhor candidato, com histerese para não oscilar entre caminhos quase iguais. Quando
um vizinho cai, passa-se de imediato para o melhor candidato seguinte, sem esperar
pelo próximo anúncio, e a ativação é refeita pelo novo caminho.

Toda a lógica é independente de sockets: cada método devolve ações
(alvo, mensagem, excluir) que o Node executa; alvo "*" = todos os vizinhos menos 'excluir'.
"""
import threading
import time

ANNOUNCE_INTERVAL = 5.0
PING_INTERVAL = 20.0
ROUTE_TIMEOUT = 3 * ANNOUNCE_INTERVAL   # candidato sem anúncio há este tempo -> expira


class Cand:
    """Último anúncio recebido de um vizinho."""
    def __init__(self, hops, delay, seq, path):
        self.hops, self.delay, self.seq, self.path = hops, delay, seq, path
        self.ts = time.time()


class Route:
    def __init__(self, server, flow):
        self.server, self.flow = server, flow
        self.source = False      # este nó é o servidor do fluxo
        self.seq = -1            # maior seq vista
        self.cands = {}          # vizinho -> Cand
        self.origin = None
        self.dests = set()
        self.local = False       # este nó consome o fluxo
        self.fwd_seq, self.fwd_key = -1, None
        self.last_ping = -1                # maior seq de PING já tratada
        self.ping_seq = int(time.time())   # seq dos PING gerados (servidor); por tempo, sobrevive a reinícios

    @property
    def active(self):
        return bool(self.dests) or self.local


class Router:
    def __init__(self, node_id, log, metric="hops"):
        self.id, self.log, self.metric = node_id, log, metric
        self.routes = {}         # (server, flow) -> Route
        self.want = set()        # fluxos que este nó quer consumir (mesmo antes de haver rota)
        self.seq = int(time.time())   # seq inicial por tempo: sobrevive a reinícios
        self.lock = threading.RLock()

    # ---------- auxiliares ----------
    def _key(self, c):
        return (c.hops, c.delay) if self.metric == "hops" else (c.delay, c.hops)

    def _worth(self, b, c):
        """Vale a pena trocar do candidato atual c para b? (histerese)"""
        if self.metric == "hops":
            return b.hops < c.hops or (b.hops == c.hops and b.delay < c.delay * 0.8 - 1)
        return b.delay < c.delay * 0.8 - 1

    def _msg(self, kind, r):
        return {"type": kind, "from": self.id, "server": r.server, "flow": r.flow}

    def _activity(self, r, was):
        """Ações quando a rota passa de inativa a ativa (ou vice-versa)."""
        if r.active == was:
            return []
        name = f"{r.server}/{r.flow}"
        self.log(f"rota {name} {'ATIVADA' if r.active else 'desativada'}")
        if r.source or r.origin is None:
            return []
        return [(r.origin, self._msg("ACTIVATE" if r.active else "DEACTIVATE", r), None)]

    def _reselect(self, r):
        now = time.time()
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
            self.log(f"rota {name}: origem {old or '-'} -> {new} "
                     f"({c.hops} saltos, {c.delay:.1f} ms)")
        else:
            self.log(f"rota {name}: perdi a origem {old}, sem caminho")
        acts = []
        if r.active:
            if new:
                acts.append((new, self._msg("ACTIVATE", r), None))
            if old:
                acts.append((old, self._msg("DEACTIVATE", r), None))
        return acts

    # ---------- servidor ----------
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

    # ---------- mensagens recebidas ----------
    def on_announce(self, frm, m, link_ms):
        server, flow, path = m["server"], m["flow"], m["path"]
        if server == self.id or self.id in path:
            return []
        key = (server, flow)
        with self.lock:
            r = self.routes.get(key)
            if r is None:
                r = self.routes[key] = Route(server, flow)
                self.log(f"nova rota anunciada: {server}/{flow}")
            prev = r.cands.get(frm)
            if prev and m["seq"] < prev.seq:
                return []
            r.seq = max(r.seq, m["seq"])
            r.cands[frm] = Cand(m["metric"] + 1, m["delay"] + link_ms, m["seq"], path)
            acts = []
            if key in self.want and not r.local:
                was = r.active
                r.local = True
                acts += self._activity(r, was)   # origem ainda pode ser None: ativa-se no _reselect
            acts += self._reselect(r)
            # reenvio: 1x por seq e de novo só se aparecer um caminho melhor nessa ronda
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
                self.log(f"ACTIVATE de {frm} para fluxo desconhecido {server}/{flow}")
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
        """Expira candidatos antigos e apaga rotas inativas sem caminho."""
        acts = []
        with self.lock:
            for key, r in list(self.routes.items()):
                if r.source:
                    continue
                acts += self._reselect(r)
                if not r.cands and not r.active:
                    del self.routes[key]
                    self.log(f"rota {key[0]}/{key[1]} expirou")
        return acts

    def refresh_activations(self):
        """Repete o ACTIVATE para a origem de cada rota ativa (refresh periódico)."""
        with self.lock:
            return [(r.origin, self._msg("ACTIVATE", r), None)
                    for r in self.routes.values()
                    if r.active and not r.source and r.origin is not None]

    # ---------- cliente local ----------
    def resolve(self, text):
        """'S1/F1' -> (S1, F1); sem argumento, só se houver uma única rota remota."""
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
                self.log(f"{server}/{flow} ainda não anunciado; ativo quando chegar o anúncio")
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

    # ---------- consulta ----------
    def destinations(self, server, flow):
        """Para onde reenviar os dados do fluxo (usado nas etapas 3/4)."""
        with self.lock:
            r = self.routes.get((server, flow))
            return set(r.dests) if r and r.active else set()

    def table(self):
        with self.lock:
            lines = []
            for (s, f), r in sorted(self.routes.items()):
                if r.source:
                    org, met = "-", "0 saltos"
                else:
                    c = r.cands.get(r.origin)
                    org = r.origin or "-"
                    met = f"{c.hops} saltos/{c.delay:.1f}ms" if c else "sem caminho"
                dest = sorted(r.dests) + (["(local)"] if r.local else [])
                alt = ",".join(sorted(n for n in r.cands if n != r.origin)) or "-"
                lines.append(f"    {s}/{f:6} origem={org:5} métrica={met:18} "
                             f"destinos={','.join(dest) or '-':14} "
                             f"estado={'ativa' if r.active else 'inativa':8} alternativas={alt}")
            return lines

    # ---------- PING (etapa 3) ----------
    def new_pings(self, flow=None):
        """Servidor: gera um PING por fluxo com destinos ativos (ou só do 'flow' indicado)."""
        acts = []
        with self.lock:
            for r in self.routes.values():
                if not r.source or (flow and r.flow != flow):
                    continue
                name = f"{r.server}/{r.flow}"
                if not r.dests:
                    if flow:
                        self.log(f"{name}: sem destinos ativos, PING não enviado")
                    continue
                r.ping_seq += 1
                msg = {"type": "PING", "from": self.id, "server": r.server, "flow": r.flow,
                       "seq": r.ping_seq, "ts": time.time(), "path": [self.id], "delay": 0.0}
                self.log(f"PING {name} #{r.ping_seq} enviado para {','.join(sorted(r.dests))}")
                acts += [(d, msg, None) for d in sorted(r.dests)]
        return acts

    def on_ping(self, frm, m, link_ms):
        server, flow, path = m["server"], m["flow"], m["path"]
        name = f"{server}/{flow}"
        with self.lock:
            r = self.routes.get((server, flow))
            if r is None:
                self.log(f"PING de {frm} para fluxo desconhecido {name}")
                return []
            if self.id in path or m["seq"] <= r.last_ping:
                return []                                  # ciclo ou duplicado
            r.last_ping = m["seq"]
            path = path + [self.id]
            delay = m["delay"] + link_ms
            route = ">".join(path)
            note = "" if frm == r.origin else f" (aviso: veio de {frm}, a origem atual é {r.origin})"
            if r.local:
                elapsed = (time.time() - m["ts"]) * 1000
                self.log(f"PING {name} #{m['seq']} CHEGOU: {route} "
                         f"({len(path) - 1} saltos, {delay:.1f} ms somados, "
                         f"{elapsed:.1f} ms medidos){note}")
            else:
                self.log(f"PING {name} #{m['seq']} via {route}{note}")
            out = dict(m, **{"from": self.id, "path": path, "delay": round(delay, 2)})
            return [(d, out, None) for d in sorted(r.dests)]