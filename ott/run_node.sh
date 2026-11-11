#!/bin/bash
# Uso:
#   run_node.sh --id O1 --bootstrap IP ...   nó em foreground (manual)
#   run_node.sh all [SESSAO]                 (no WSL) arranca todos os nós da sessão CORE
#   run_node.sh auto | start                 (dentro de um nó) arranca o nó em background
#   run_node.sh kill [clean]                 (dentro de um nó) mata o nó
#   run_node.sh id                           (dentro de um nó) imprime o id deste nó
#   Na consola de um nó: routes | peers | nodes | hello | play S/F | stop S/F | probe F | start | kill [clean]
DIR="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
BOOT=10.0.22.10
CFG="$DIR/config/underlay_topology_config.json"

node_id() {
  N=$(hostname | tr -dc 0-9)
  case $N in
    16) echo S16 ;;
    26) echo S26 ;;
    [1-9]|10) echo O$N ;;
    *) echo C$N ;;
  esac
}

# --- comandos escritos na consola de um nó (links para este script) ---
case "$(basename "$0")" in
start)
  exec "$DIR/run_node.sh" auto
  ;;
routes|peers|nodes|hello|play|stop|probe)
  ID=$(node_id); FIFO=/tmp/ott_$ID.in; LOG=/tmp/ott_$ID.log
  [ -p "$FIFO" ] || { echo "o nó $ID não está a correr (falta $FIFO)"; exit 1; }
  START=$(stat -c %s "$LOG")
  echo "$(basename "$0") $*" > "$FIFO"
  sleep 0.7
  # se o tail em direto já está a mostrar o log, não repetir a resposta
  [ -n "${OTT_TAIL:-}" ] || tail -c +$((START + 1)) "$LOG"
  exit 0
  ;;
esac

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
auto|start)
  ID=$(node_id)
  case $ID in
    S16) ARGS="--config $CFG --serve F1 --serve F2" ;;
    S26) ARGS="--bootstrap $BOOT --serve F1" ;;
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