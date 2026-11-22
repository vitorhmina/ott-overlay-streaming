#!/bin/bash
# Uso:
#   run_node.sh --id O1 --bootstrap IP ...   nó em foreground (manual)
#   run_node.sh all [CONFIG] [SESSAO]        (no WSL) arranca todos os nós da config que existem
#                                            na sessão CORE; CONFIG = nome em config/ ou caminho
#   run_node.sh auto                         (dentro de um nó) arranca o nó em background
#
# O id de cada nó e o seu papel (bootstrapper, serve, play) vêm da config: um nó é o
# da config que tem um dos seus IPs (ver topo.py). A config ativa é a dada ao 'all'
# (guardada em /tmp/ott_config), ou $OTT_CONFIG, ou a da topologia underlay.
#   run_node.sh kill [clean]                 (dentro de um nó) mata o nó
#   run_node.sh id                           (dentro de um nó) imprime o id deste nó
#   Na consola de um nó: escreve 'commands' para ver a lista.
#
# TABELA DE COMANDOS (fonte única: 'commands' e o deploy.sh leem estas linhas)
# formato:  #@ nome|uso|descrição|tipo
# tipos: node = enviado ao processo do nó pelo FIFO | local = tratado neste script | func = função do bashrc (sem link)
#@ routes|routes|tabela de rotas (origem, métrica, destinos, estado)|node
#@ peers|peers|vizinhos ligados, RTT e vizinhos em falta|node
#@ nodes|nodes|nós registados (só no bootstrapper)|node
#@ hello|hello|envia HELLO a todos os vizinhos|node
#@ play|play SERVIDOR/FLUXO|ativa um fluxo (ex: play S16/F1)|node
#@ stop|stop SERVIDOR/FLUXO|desativa um fluxo (ex: stop S16/F1)|node
#@ probe|probe FLUXO|só no servidor: envia um PING agora (ex: probe F1)|node
#@ start|start|arranca este nó em background|local
#@ kill|kill [clean]|mata este nó (clean = saída limpa com LEAVE)|func
#@ cls|cls|limpa a consola e o histórico de ecrã|local
#@ commands|commands|lista os comandos disponíveis|local

DIR="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"

# nome (cenario1) ou caminho de uma config -> caminho absoluto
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

# Routers do CORE onde o arranque do Quagga falhou (zebra a correr, ospfd não):
# reinicia o encaminhamento nesses routers, como o CORE o arranca.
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
    echo "OSPF não estava a correr em: ${fixed[*]} (reiniciado)"
  fi
}

# Espera (até 90 s) que cada nó da config chegue ao bootstrapper por IP;
# no fim lista os que não chegam (problema de encaminhamento no underlay).
wait_routes() {
  local boot_ip=$1 s tmp pending=("${@:2}") still deadline=$((SECONDS + 90))
  echo "à espera que todos os nós cheguem ao bootstrapper ($boot_ip) ..."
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
    echo "encaminhamento OK: todos os nós chegam ao bootstrapper"
  else
    echo "AVISO: sem caminho até ao bootstrapper (vão continuar a tentar):"
    for s in "${pending[@]}"; do echo "    ${ID_OF[$s]} ($(basename "$s"))"; done
  fi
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
  [ -n "$ID" ] || { echo "este nó não está em $CFG"; exit 1; }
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
  [ -n "$ID" ] || { echo "este nó não está em $CFG"; exit 1; }
  ARGS="$(python3 -B "$DIR/topo.py" "$CFG" args "$ID") ${EXTRA_ARGS:-}"
  FIFO=/tmp/ott_$ID.in; LOG=/tmp/ott_$ID.log
  if pgrep -f "ott.py --id $ID( |\$)" >/dev/null; then
    echo "$ID já está a correr (usa 'kill' primeiro)"
    exit 1
  fi
  rm -f "$FIFO"; mkfifo "$FIFO"
  echo "$DIR/run_node.sh --id $ID $ARGS" > /tmp/ott_$ID.cmd
  setsid nohup bash -c "exec 3<>$FIFO; exec python3 -B $DIR/ott.py --id $ID $ARGS <&3 >>$LOG 2>&1" >/dev/null 2>&1 </dev/null &
  echo "$ID arrancou"
  ;;
all)
  # argumentos por qualquer ordem: uma pasta é a sessão CORE, o resto é a config
  SESS=
  for a in "${@:2}"; do
    if [ -d "$a" ]; then SESS=$a; else CFG=$(resolve_cfg "$a"); fi
  done
  SESS=${SESS:-$(ls -d /tmp/pycore.* 2>/dev/null | head -1)}
  [ -f "$CFG" ] || { echo "config não encontrada: $CFG"; exit 1; }
  [ -d "$SESS" ] || { echo "sessão CORE não encontrada (/tmp/pycore.*)"; exit 1; }
  echo "config: $CFG"
  echo "sessão CORE: $SESS"
  pkill -f ott.py; sleep 1; rm -f /tmp/ott_* /tmp/all.out
  echo "$CFG" > /tmp/ott_config

  # cada nó da sessão descobre o seu id; os que não estão na config ficam de fora
  BOOT_ID=$(python3 -B "$DIR/topo.py" "$CFG" boot)
  BOOT_SOCK=; OTHERS=(); N=0; declare -A ID_OF
  for s in "$SESS"/*; do
    [ -S "$s" ] || continue
    id=$(vcmd -c "$s" -- "$DIR/run_node.sh" id 2>/dev/null)
    [ -n "$id" ] || continue
    N=$((N + 1)); ID_OF[$s]=$id
    if [ "$id" = "$BOOT_ID" ]; then BOOT_SOCK=$s; else OTHERS+=("$s"); fi
  done
  [ -n "$BOOT_SOCK" ] || { echo "o bootstrapper $BOOT_ID não está nesta sessão (config errada?)"; exit 1; }

  # o overlay assenta no encaminhamento IP do underlay: confirmar que funciona
  fix_routing
  wait_routes "$(python3 -B "$DIR/topo.py" "$CFG" ip "$BOOT_ID")" "${OTHERS[@]}"

  run() {
    echo "a lançar $(basename "$1") ..."
    vcmd -c "$1" -- bash -c "$DIR/run_node.sh auto; exec sleep infinity" >>/tmp/all.out 2>&1 </dev/null &
    sleep 0.3
  }
  run "$BOOT_SOCK"; sleep 2
  for s in "${OTHERS[@]}"; do run "$s"; done
  sleep 5
  echo "--- resposta dos nós ---"
  cat /tmp/all.out
  echo "--- $(ls /tmp/ott_*.log 2>/dev/null | wc -l) logs, $(pgrep -fc ott.py) processos (esperado: $N e $N) ---"
  ;;
*)
  exec python3 -B "$DIR/ott.py" "$@"
  ;;
esac