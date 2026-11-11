#!/bin/bash
# Copia o código para a pasta de onde todos os nós do CORE correm.
# Uso: ./deploy.sh   (destino /opt/ott)   ou   DEPLOY_DIR=/tmp/ott ./deploy.sh
set -euo pipefail
cd "$(dirname "$0")"
TARGET="${DEPLOY_DIR:-/opt/ott}"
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
echo "syntax OK"
mkdir -p "$TARGET"
find "$TARGET" -mindepth 1 -delete
cp src/*.py run_node.sh "$TARGET"/
[ -d config ] && cp -r config "$TARGET"/
chmod +x "$TARGET"/run_node.sh "$TARGET"/ott.py
for c in routes peers nodes hello play stop; do ln -sf "$TARGET/run_node.sh" /usr/local/bin/$c; done
echo "deployed to $TARGET, code version: $(python3 -B "$TARGET"/ott.py --version)"
