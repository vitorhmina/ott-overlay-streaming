#!/bin/bash
# Copia o código para a pasta de onde todos os nós do CORE correm.
# Uso: ./deploy.sh   (destino /opt/ott)   ou   DEPLOY_DIR=/tmp/ott ./deploy.sh
set -euo pipefail
cd "$(dirname "$0")"
TARGET="${DEPLOY_DIR:-/opt/ott}"

# verificações antes de copiar
bash -n run_node.sh || { echo "SYNTAX ERROR in run_node.sh"; exit 1; }
python3 - << 'PY'
import pathlib, sys
ok = True
for p in pathlib.Path("src").glob("*.py"):
    try:
        compile(p.read_text(), str(p), "exec")
    except SyntaxError as e:
        print(f"SYNTAX ERROR in {p}: {e}"); ok = False
sys.exit(0 if ok else 1)
PY
if python3 -m pyflakes --version >/dev/null 2>&1; then
    python3 -m pyflakes src/*.py || { echo "PYFLAKES: nomes indefinidos ou imports em falta"; exit 1; }
fi
echo "syntax OK"

mkdir -p "$TARGET"
find "$TARGET" -mindepth 1 -delete
cp src/*.py run_node.sh "$TARGET"/
[ -d config ] && cp -r config "$TARGET"/
chmod +x "$TARGET"/run_node.sh "$TARGET"/ott.py
rm -f /usr/local/bin/kill /usr/local/bin/killnode /usr/local/bin/startnode
for c in routes peers nodes hello play stop probe start; do ln -sf "$TARGET/run_node.sh" /usr/local/bin/$c; done

# bloco do bashrc: substitui sempre o anterior (versão antiga sem marcadores incluída)
sed -i '/^# OTT live log$/,/^fi$/d' /etc/bash.bashrc
sed -i '/^# >>> OTT >>>$/,/^# <<< OTT <<<$/d' /etc/bash.bashrc
cat >> /etc/bash.bashrc << 'EOF'
# >>> OTT >>>
if [ -n "$PS1" ] && [[ "$(hostname)" =~ ^n[0-9]+$ ]]; then
  # 'kill' sem argumentos (ou 'kill clean') mata o nó OTT; com argumentos é o kill normal
  kill() {
    if [ $# -eq 0 ] || [ "$1" = clean ]; then
      /opt/ott/run_node.sh kill "$@"
    else
      builtin kill "$@"
    fi
  }
  if [ -z "$OTT_TAIL" ]; then
    export OTT_TAIL=1
    OTT_ID=$(/opt/ott/run_node.sh id)
    if [ -f "/tmp/ott_$OTT_ID.cmd" ]; then
      echo "== $OTT_ID: comando de arranque =="
      cat "/tmp/ott_$OTT_ID.cmd"
      history -s "$(cat /tmp/ott_$OTT_ID.cmd)"     # fica no 'history' e na seta para cima
      echo "== arranque (registo, vizinhos) =="
      grep -E "a arrancar|a escutar|registado|vizinhos|eu ligo|à espera|aviso" "/tmp/ott_$OTT_ID.log" | head -n 12
      echo "== em direto =="
    fi
    tail -n 0 -F "/tmp/ott_$OTT_ID.log" 2>/dev/null &
    trap 'builtin kill $(jobs -p) 2>/dev/null' EXIT
  fi
fi
# <<< OTT <<<
EOF

echo "deployed to $TARGET, code version: $(python3 -B "$TARGET"/ott.py --version)"