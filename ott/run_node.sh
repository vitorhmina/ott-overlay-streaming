#!/bin/bash
# Uso:
#   run_node.sh --id O1 --bootstrap IP ...   nó em foreground (manual)
#   run_node.sh auto                         (dentro de um nó) arranca o nó em background
#   run_node.sh all [SESSAO]                 (no WSL) arranca todos os nós da sessão CORE
#   routes | peers | nodes | hello | play S/F | stop S/F   (na consola de um nó; são links para este script)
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

# --- comandos escritos na consola de um nó ---
case "$(basename "$0")" in
routes|peers|nodes|hello|play|stop)
  ID=$(node_id); FIFO=/tmp/ott_$ID.in; LOG=/tmp/ott_$ID.log
  [ -p "$FIFO" ] || { echo "o nó $ID não está a correr (falta $FIFO)"; exit 1; }
  START=$(stat -c %s "$LOG")
  echo "$(basename "$0") $*" > "$FIFO"
  sleep 0.7
  tail -c +$((START + 1)) "$LOG"
  exit 0
  ;;
esac

case "${1:-}" in
auto)
  ID=$(node_id)
  case $ID in
    S16) ARGS="--config $CFG --serve F1 --serve F2" ;;
    S26) ARGS="--bootstrap $BOOT --serve F1" ;;
    *)   ARGS="--bootstrap $BOOT $EXTRA_ARGS" ;;
  esac
  FIFO=/tmp/ott_$ID.in; LOG=/tmp/ott_$ID.log
  rm -f "$FIFO"; mkfifo "$FIFO"
  setsid nohup bash -c "exec 3<>$FIFO; exec python3 -B $DIR/ott.py --id $ID $ARGS <&3 >$LOG 2>&1" >/dev/null 2>&1 </dev/null &
  echo "$ID arrancou"
  ;;
all)
  SESS=${2:-$(ls -d /tmp/pycore.* | head -1)}
  run() { vcmd -c "$SESS/n$1" -- env EXTRA_ARGS="$2" setsid "$DIR/run_node.sh" auto </dev/null >/dev/null 2>&1 & }
  run 16 ""; sleep 2
  for n in 1 2 3 4 5 6 7 8 9 10 26; do run $n ""; done
  for n in 17 18 19 20 22 23 24 25 27 28 29 30 31; do run $n ""; done
  run 21 "--play S16/F1"
  wait
  ;;
*)
  exec python3 -B "$DIR/ott.py" "$@"
  ;;
esac