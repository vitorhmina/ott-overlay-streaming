#!/bin/bash
# Usage:
#   run_node.sh --id O1 --bootstrap IP ...   run one node in the foreground (manual)
#   run_node.sh all [CONFIG] [SESSION] [--metric hops|delay]
#                                            (from WSL) start every config node found in the
#                                            CORE session; CONFIG = name in config/ or a path
#   run_node.sh auto                         (inside a node) start this node in the background
#   run_node.sh kill [clean]                 (inside a node) kill this node
#   run_node.sh id                           (inside a node) print this node's id
#
# A CORE node finds its id by looking for one of its IPs in the config. The config is
# $OTT_CONFIG, else the one given to 'all', else the underlay topology's.
#
# Console commands, read by 'commands' and by deploy.sh: #@ name|usage|description|kind
# kind: node = sent to the node through its FIFO, local = handled here, func = bashrc function
#@ routes|routes|route table (origin, metric, destinations, state)|node
#@ peers|peers|connected neighbors, RTT and missing neighbors|node
#@ nodes|nodes|registered nodes (bootstrapper only)|node
#@ video|video|video packets received and forwarded per flow, frames played|node
#@ hello|hello|send HELLO to every neighbor|node
#@ play|play SERVER/FLOW|activate a flow (e.g. play S1/F1)|node
#@ stop|stop SERVER/FLOW|deactivate a flow (e.g. stop S1/F1)|node
#@ probe|probe FLOW|server only: send a PING now (e.g. probe F1)|node
#@ logs|logs [on/off]|show the PING and VIDEO statistics lines in the consoles (off after 'all')|local
#@ watch|watch SERVER/FLOW|play a flow in a window (e.g. watch S1/F1; add --headless without a display)|local
#@ start|start|start this node in the background|local
#@ kill|kill [clean]|kill this node (clean = leave cleanly with LEAVE)|func
#@ cls|cls|clear the console and its scrollback|local
#@ commands|commands|list the available commands|local

DIR="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
LOGS_ON=/tmp/ott_logs_on      # if it exists, the consoles show the PING/VIDEO lines ('logs on')

# config name (e.g. cenario1) or path, to an absolute path
resolve_cfg() {
  case "$1" in
    */*|*.json) readlink -f "$1" ;;
    *) echo "$DIR/config/$1.json" ;;
  esac
}
if [ -n "${OTT_CONFIG:-}" ]; then
  CFG=$(resolve_cfg "$OTT_CONFIG")
elif [ -f /tmp/ott_config ]; then
  CFG=$(cat /tmp/ott_config)
else
  CFG="$DIR/config/underlay_topology_config.json"
fi

node_id() {
  python3 -B "$DIR/topo.py" "$CFG" id 2>/dev/null
}

# Sometimes CORE starts zebra but not ospfd on a router, which then only knows its own
# networks. Restart the routing of those routers the same way CORE starts it.
fix_routing() {
  local s n conf fixed=()
  for s in "$SESS"/*; do
    [ -S "$s" ] || continue
    n=$(basename "$s"); conf="$SESS/$n.conf"
    grep -rqs "router ospf" "$conf/usr.local.etc.quagga/" || continue
    vcmd -c "$s" -- pgrep -x ospfd >/dev/null 2>&1 && continue
    vcmd -c "$s" -- pkill -x zebra >/dev/null 2>&1
    vcmd -c "$s" -- bash -c "cd $conf && bash quaggaboot.sh zebra" >/dev/null 2>&1
    fixed+=("$n")
  done
  if [ ${#fixed[@]} -gt 0 ]; then
    echo "OSPF was not running on: ${fixed[*]} (restarted)"
  fi
}

# Docker sets the host firewall to drop forwarded packets, and with bridge-nf-call-* on,
# CORE's links (host bridges) go through it: every packet between nodes is lost.
fix_bridges() {
  local f changed=
  for f in /proc/sys/net/bridge/bridge-nf-call-*; do
    [ -e "$f" ] && [ "$(cat "$f")" != 0 ] && { echo 0 > "$f"; changed=1; }
  done
  if [ -n "$changed" ]; then
    echo "the host firewall was filtering CORE's links (Docker?): turned off, OSPF needs ~40 s"
  fi
}

# Wait (up to 60 s, usually a few) until every config node reaches the bootstrapper,
# then list the ones that still cannot (an underlay routing problem).
wait_routes() {
  local boot_ip=$1 s tmp pending=("${@:2}") still deadline=$((SECONDS + 60))
  echo "waiting for every node to reach the bootstrapper ($boot_ip) ..."
  while [ ${#pending[@]} -gt 0 ] && [ $SECONDS -lt $deadline ]; do
    tmp=$(mktemp -d)
    for s in "${pending[@]}"; do
      ( vcmd -c "$s" -- ping -c1 -W1 "$boot_ip" >/dev/null 2>&1 && touch "$tmp/$(basename "$s")" ) &
    done
    wait
    still=()
    for s in "${pending[@]}"; do [ -e "$tmp/$(basename "$s")" ] || still+=("$s"); done
    rm -rf "$tmp"; pending=("${still[@]}")
    [ ${#pending[@]} -gt 0 ] && sleep 3
  done
  if [ ${#pending[@]} -eq 0 ]; then
    echo "routing OK: every node reaches the bootstrapper"
  else
    echo "WARNING: no path to the bootstrapper (they will keep retrying):"
    for s in "${pending[@]}"; do echo "    ${ID_OF[$s]} ($(basename "$s"))"; done
  fi
}

# --- commands typed in a node console (symlinks to this script) ---
NAME="$(basename "$0")"
if [ "$NAME" != run_node.sh ]; then
  KIND=$(grep -m1 "^#@ $NAME|" "$DIR/run_node.sh" | cut -d'|' -f4)
  case "$KIND" in
  node)
    ID=$(node_id); FIFO=/tmp/ott_$ID.in; LOG=/tmp/ott_$ID.log
    [ -p "$FIFO" ] || { echo "node $ID is not running (no $FIFO)"; exit 1; }
    START=$(stat -c %s "$LOG")
    echo "$NAME $*" > "$FIFO"
    sleep 0.7
    # if the live tail is already showing the log, don't print the answer twice
    if [ -z "${OTT_TAIL:-}" ]; then
      tail -c +$((START + 1)) "$LOG"
    elif [ "$NAME" = probe ] && [ ! -e "$LOGS_ON" ]; then
      tail -c +$((START + 1)) "$LOG" | grep "] PING "   # the console hides PING lines: show the answer
    fi
    exit 0
    ;;
  local)
    case "$NAME" in
      start) exec "$DIR/run_node.sh" auto ;;
      watch)
        ID=$(node_id)
        [ -n "$ID" ] || { echo "this node is not in $CFG"; exit 1; }
        PORT=$(python3 -B "$DIR/topo.py" "$CFG" port "$ID")
        exec python3 -B "$DIR/player.py" "$@" --port $((PORT + 2))
        ;;
      logs)
        case "${1:-}" in
          on) touch "$LOGS_ON" ;;
          off) rm -f "$LOGS_ON" ;;
          "") ;;
          *) echo "usage: logs [on|off]"; exit 1 ;;
        esac
        if [ -e "$LOGS_ON" ]; then s=on; else s=off; fi
        echo "PING and VIDEO lines: $s in every console (always kept in /tmp/ott_<ID>.log)"
        ;;
      cls) printf '\033[H\033[2J\033[3J' ;;
      commands)
        echo "Commands available on $(node_id):"
        grep '^#@ ' "$DIR/run_node.sh" | sed 's/^#@ //' | while IFS='|' read -r name usage desc kind; do
          printf "  %-26s %s\n" "$usage" "$desc"
        done
        ;;
    esac
    exit 0
    ;;
  *)
    echo "$NAME: unknown command (try 'commands')"
    exit 1
    ;;
  esac
fi

case "${1:-}" in
id)
  node_id
  ;;
logfilter)
  # the console's live log (bashrc): hides the periodic PING and VIDEO lines unless 'logs on'
  while IFS= read -r line; do
    if [ ! -e "$LOGS_ON" ]; then
      case "$line" in
        *"] PING "*" sent to "*|*"] PING "*" ARRIVED: "*|*"] PING "*" via "*|*"] VIDEO "*" fps), "*) continue ;;
      esac
    fi
    printf '%s\n' "$line"
  done
  ;;
kill)
  ID=$(node_id)
  [ -n "$ID" ] || { echo "this node is not in $CFG"; exit 1; }
  if [ "${2:-}" = clean ]; then
    if [ -p /tmp/ott_$ID.in ] && pgrep -f "ott.py --id $ID( |\$)" >/dev/null; then
      echo quit > /tmp/ott_$ID.in
      echo "$ID: clean exit (LEAVE sent)"
    else
      echo "$ID: was not running"
    fi
  else
    # SIGKILL: a crash, and it also ends a process frozen with SIGSTOP (SIGTERM would wait)
    if pkill -KILL -f "ott.py --id $ID( |\$)"; then
      while pgrep -f "ott.py --id $ID( |\$)" >/dev/null; do sleep 0.1; done
      echo "$ID: killed (like a crash)"
    else
      echo "$ID: was not running"
    fi
  fi
  ;;
auto)
  ID=$(node_id)
  [ -n "$ID" ] || { echo "this node is not in $CFG"; exit 1; }
  ARGS="$(python3 -B "$DIR/topo.py" "$CFG" args "$ID") ${EXTRA_ARGS:-}"
  # metric chosen by the last 'all' (every node must use the same one)
  METRIC=$(cat /tmp/ott_metric 2>/dev/null || echo hops)
  [ "$METRIC" = hops ] || ARGS="$ARGS --metric $METRIC"
  FIFO=/tmp/ott_$ID.in; LOG=/tmp/ott_$ID.log
  if pgrep -f "ott.py --id $ID( |\$)" >/dev/null; then
    if ps -o stat= -p "$(pgrep -f "ott.py --id $ID( |\$)" | head -1)" | grep -q T; then
      echo "$ID is running but frozen (SIGSTOP): 'pkill -CONT -f \"ott.py --id $ID\"' resumes it, 'kill' ends it"
      exit 1
    fi
    echo "$ID is already running (use 'kill' first)"
    exit 1
  fi
  # the node reads its console commands from a FIFO, so they can be sent from any shell
  rm -f "$FIFO"; mkfifo "$FIFO"
  echo "$DIR/run_node.sh --id $ID $ARGS" > /tmp/ott_$ID.cmd
  setsid nohup bash -c "exec 3<>$FIFO; exec python3 -B $DIR/ott.py --id $ID $ARGS <&3 >>$LOG 2>&1" >/dev/null 2>&1 </dev/null &
  echo "$ID started"
  ;;
all)
  # arguments in any order: --metric hops|delay, a directory is the CORE session,
  # anything else is the config
  SESS=; METRIC=hops
  set -- "${@:2}"
  while [ $# -gt 0 ]; do
    case "$1" in
      --metric) METRIC=${2:-}; shift 2 || shift ;;
      *) if [ -d "$1" ]; then SESS=$1; else CFG=$(resolve_cfg "$1"); fi; shift ;;
    esac
  done
  case "$METRIC" in hops|delay) ;; *) echo "--metric must be hops or delay"; exit 1 ;; esac
  SESS=${SESS:-$(ls -d /tmp/pycore.* 2>/dev/null | head -1)}
  [ -f "$CFG" ] || { echo "config not found: $CFG"; exit 1; }
  [ -d "$SESS" ] || { echo "CORE session not found (/tmp/pycore.*)"; exit 1; }
  echo "config: $CFG"
  echo "CORE session: $SESS"
  echo "metric: $METRIC"
  pkill -KILL -f ott.py; sleep 1; rm -f /tmp/ott_* /tmp/all.out
  echo "$CFG" > /tmp/ott_config
  echo "$METRIC" > /tmp/ott_metric

  # each session node works out its id; nodes not in the config are skipped
  BOOT_ID=$(python3 -B "$DIR/topo.py" "$CFG" boot)
  BOOT_SOCK=; OTHERS=(); N=0; declare -A ID_OF
  for s in "$SESS"/*; do
    [ -S "$s" ] || continue
    id=$(vcmd -c "$s" -- "$DIR/run_node.sh" id 2>/dev/null)
    [ -n "$id" ] || continue
    N=$((N + 1)); ID_OF[$s]=$id
    if [ "$id" = "$BOOT_ID" ]; then BOOT_SOCK=$s; else OTHERS+=("$s"); fi
  done
  [ -n "$BOOT_SOCK" ] || { echo "bootstrapper $BOOT_ID is not in this session (wrong config?)"; exit 1; }

  # the overlay runs on top of the underlay's IP routing: make sure it works
  fix_bridges
  fix_routing
  wait_routes "$(python3 -B "$DIR/topo.py" "$CFG" ip "$BOOT_ID")" "${OTHERS[@]}"

  run() {
    echo "starting $(basename "$1") ..."
    vcmd -c "$1" -- bash -c "$DIR/run_node.sh auto; exec sleep infinity" >>/tmp/all.out 2>&1 </dev/null &
    sleep 0.3
  }
  run "$BOOT_SOCK"; sleep 2
  for s in "${OTHERS[@]}"; do run "$s"; done
  sleep 5
  echo "--- node output ---"
  cat /tmp/all.out
  echo "--- $(ls /tmp/ott_*.log 2>/dev/null | wc -l) logs, $(pgrep -fc ott.py) processes (expected: $N and $N) ---"
  ;;
*)
  exec python3 -B "$DIR/ott.py" "$@"
  ;;
esac
