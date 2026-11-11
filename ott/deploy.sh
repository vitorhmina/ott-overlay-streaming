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
else
    echo "(pyflakes não instalado: pip install pyflakes para detetar nomes indefinidos)"
fi
echo "syntax OK"

mkdir -p "$TARGET"
find "$TARGET" -mindepth 1 -delete
cp src/*.py run_node.sh "$TARGET"/
[ -d config ] && cp -r config "$TARGET"/
chmod +x "$TARGET"/run_node.sh "$TARGET"/ott.py
for c in routes peers nodes hello play stop probe; do ln -sf "$TARGET/run_node.sh" /usr/local/bin/$c; done

# mostrar o log do nó em direto em cada consola CORE nova
if ! grep -q "OTT live log" /etc/bash.bashrc; then
cat >> /etc/bash.bashrc << 'EOF'
# OTT live log
if [ -n "$PS1" ] && [[ "$(hostname)" =~ ^n[0-9]+$ ]] && [ -z "$OTT_TAIL" ]; then
  export OTT_TAIL=1
  tail -n 0 -F "/tmp/ott_$(/opt/ott/run_node.sh id).log" 2>/dev/null &
  trap 'kill $(jobs -p) 2>/dev/null' EXIT
fi
EOF
fi

echo "deployed to $TARGET, code version: $(python3 -B "$TARGET"/ott.py --version)"