#!/bin/bash
# Deploy the code to the single directory that all CORE nodes run from.
# Usage: ./deploy.sh                      (default target /opt/ott)
#        DEPLOY_DIR=/tmp/ott ./deploy.sh
set -euo pipefail
cd "$(dirname "$0")"
TARGET="${DEPLOY_DIR:-/opt/ott}"

# 1. Syntax check first: never deploy code that doesn't even compile.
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

# 2. Wipe the target completely (no stale files / bytecode), then copy fresh.
mkdir -p "$TARGET"
find "$TARGET" -mindepth 1 -delete
cp src/*.py run_node.sh "$TARGET"/
chmod +x "$TARGET"/run_node.sh "$TARGET"/ott.py

# 3. Print the version every node must report at startup.
echo "deployed to $TARGET, code version: $(python3 -B "$TARGET"/ott.py --version)"
