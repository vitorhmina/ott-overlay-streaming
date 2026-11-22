#!/bin/bash
# Uso:
#   run_node.sh --id O1 --bootstrap IP ...   nó em foreground (manual)
#   run_node.sh all [SESSAO]                 (no WSL) arranca todos os nós da sessão CORE
#   run_node.sh auto                         (dentro de um nó) arranca o nó em background
#   run_node.sh kill [clean]                 (dentro de um nó) mata o nó
#   run_node.sh id                           (dentro de um nó) imprime o id deste nó
#   Na consola de um nó: escreve 'commands' para ver a lista.
#
# TABELA DE COMANDOS (fonte única: 'commands' e o deploy.sh leem estas linhas)
# formato:  #@ nome|uso|descrição|tipo
# tipos: node = enviado ao processo do nó pelo FIFO | local = tratado neste script | func = função do bashrc (sem link)
#@ routes|routes|tabela de rotas (origem, métrica, destinos, estado)|node
#@ peers|peers|vizinhos ligados, RTT e vizinhos em falta|node
#@ nodes|nodes|nós registados (só no bootstrapper S16)|node
#@ hello|hello|envia HELLO a todos os vizinhos|node
#@ play|play SERVIDOR/FLUXO|ativa um fluxo (ex: play S16/F1)|node
#@ stop|stop SERVIDOR/FLUXO|desativa um fluxo (ex: stop S16/F1)|node
#@ probe|probe FLUXO|só no servidor: envia um PING agora (ex: probe F1)|node
#@ start|start|arranca este nó em background|local
#@ kill|kill [clean]|mata este nó (clean = saída limpa com LEAVE)|func
#@ cls|cls|limpa a consola e o histórico de ecrã|local
#@ commands|commands|lista os comandos disponíveis|local

DIR="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
BOOT=10.0.22.10
CFG="$DIR/config/underlay_topology_config.json"

node_id() {
  # hostname já com o id (S1, O1, C1, como nos cenários 1/2) -> usa-o tal como está
  if [[ "$(hostname)" =~ ^[SOC][0-9]+$ ]]; then hostname; return; fi
  # topologia underlay: n16/n26 = servidores, n1..n10 = nós overlay, restantes = clientes
  N=$(hostname | tr -dc 0-9)
  case $N in
    16) echo S16 ;;
    26) echo S26 ;;
    [1-9]|10) echo O$N ;;
    *) echo C$N ;;
  esac
}

# --- comandos escritos na consola de um nó (links para este script) ---
NAME="$(basename "$0")"
if [ "$NAME" != run_node.sh ]; then
  KIND=$(grep -m1 "^#@ $NAME|" "$DIR/run_node.sh" | cut -d'|' -f4)
  case "$KIND" in
  node)
    ID=$(node_id); FIFO=/tmp/ott_$ID.in; LOG=/tmp/ott_$ID.log
    [ -p "$FIFO" ] || { echo "o nó $ID não está a correr (falta $FIFO)"; exit 1; }
    START=$(stat -c %s "$LOG")
    echo "$NAME $*" > "$FIFO"
    sleep 0.7
    # se o tail em direto já está a mostrar o log, não repetir a resposta
    [ -n "${OTT_TAIL:-}" ] || tail -c +$((START + 1)) "$LOG"
    exit 0
    ;;
  local)
    case "$NAME" in
      start) exec "$DIR/run_node.sh" auto ;;
      cls) printf '\033[H\033[2J\033[3J' ;;
      commands)
        echo "Comandos disponíveis em $(node_id):"
        grep '^#@ ' "$DIR/run_node.sh" | sed 's/^#@ //' | while IFS='|' read -r name usage desc kind; do
          printf "  %-26s %s\n" "$usage" "$desc"
        done
        ;;
    esac
    exit 0
    ;;
  *)
    echo "$NAME: comando desconhecido (usa 'commands')"
    exit 1
    ;;
  esac
fi

case "${1:-}" in
id)
  node_id
  ;;
kill)
  ID=$(node_id)
  if [ "${2:-}" = clean ]; then
    if [ -p /tmp/ott_$ID.in ] && pgrep -f "ott.py --id $ID( |\$)" >/dev/null; then
      echo quit > /tmp/ott_$ID.in
      echo "$ID: saída limpa (LEAVE enviado)"
    else
      echo "$ID: não estava a correr"
    fi
  else
    pkill -f "ott.py --id $ID( |\$)" && echo "$ID: morto (como um crash)" || echo "$ID: não estava a correr"
  fi
  ;;
auto)
  ID=$(node_id)
  case $ID in
    S16) ARGS="--config $CFG --serve F1 --serve F2" ;;
    S26) ARGS="--bootstrap $BOOT --serve F1 --serve F2" ;;
    *)   ARGS="--bootstrap $BOOT ${EXTRA_ARGS:-}" ;;
  esac
  FIFO=/tmp/ott_$ID.in; LOG=/tmp/ott_$ID.log
  if pgrep -f "ott.py --id $ID( |\$)" >/dev/null; then
    echo "$ID já está a correr (usa 'kill' primeiro)"
    exit 1
  fi
  rm -f "$FIFO"; mkfifo "$FIFO"
  echo "/opt/ott/run_node.sh --id $ID $ARGS" > /tmp/ott_$ID.cmd
  setsid nohup bash -c "exec 3<>$FIFO; exec python3 -B $DIR/ott.py --id $ID $ARGS <&3 >>$LOG 2>&1" >/dev/null 2>&1 </dev/null &
  echo "$ID arrancou"
  ;;
all)
  pkill -f ott.py; sleep 1; rm -f /tmp/ott_* /tmp/all.out
  SESS=${2:-$(ls -d /tmp/pycore.* | head -1)}
  echo "sessão CORE: $SESS"
  run() {
    echo "a lançar n$1 ..."
    vcmd -c "$SESS/n$1" -- env EXTRA_ARGS="$2" bash -c "$DIR/run_node.sh auto; exec sleep infinity" >>/tmp/all.out 2>&1 </dev/null &
    sleep 0.3
  }
  run 16 ""; sleep 2
  for n in 1 2 3 4 5 6 7 8 9 10 26; do run $n ""; done
  for n in 17 18 19 20 22 23 24 25 27 28 29 30 31; do run $n ""; done
  run 21 "--play S16/F1"
  sleep 5
  echo "--- resposta dos nós ---"
  cat /tmp/all.out
  echo "--- $(ls /tmp/ott_*.log 2>/dev/null | wc -l) logs, $(pgrep -fc ott.py) processos (esperado: 26 e 26) ---"
  ;;
*)
  exec python3 -B "$DIR/ott.py" "$@"
  ;;
esac