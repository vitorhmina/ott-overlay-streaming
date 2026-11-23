#!/bin/bash
# Copies the code to the folder every CORE node runs it from.
# Usage: sudo bash deploy.sh   (target /opt/ott)   or   DEPLOY_DIR=/tmp/ott bash deploy.sh
set -euo pipefail
cd "$(dirname "$0")"
TARGET="${DEPLOY_DIR:-/opt/ott}"

# checks before copying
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
    python3 -m pyflakes src/*.py || { echo "PYFLAKES: undefined names or missing imports"; exit 1; }
fi
echo "syntax OK"

mkdir -p "$TARGET"
find "$TARGET" -mindepth 1 -delete
cp src/*.py run_node.sh "$TARGET"/
[ -d config ] && cp -r config "$TARGET"/
[ -d media ] && cp -r media "$TARGET"/
chmod +x "$TARGET"/run_node.sh "$TARGET"/ott.py

# command links: remove the old ones, create one per '#@' entry in run_node.sh
for l in /usr/local/bin/*; do
  if [ -L "$l" ] && [ "$(readlink "$l")" = "$TARGET/run_node.sh" ]; then rm -f "$l"; fi
done
rm -f /usr/local/bin/kill /usr/local/bin/killnode /usr/local/bin/startnode
grep '^#@ ' run_node.sh | sed 's/^#@ //' | while IFS='|' read -r name usage desc kind; do
  if [ "$kind" != func ]; then ln -sf "$TARGET/run_node.sh" "/usr/local/bin/$name"; fi
done

# bashrc block: always replaces the previous one (older versions included)
sed -i '/^# OTT live log$/,/^fi$/d' /etc/bash.bashrc
sed -i '/^# >>> OTT >>>$/,/^# <<< OTT <<<$/d' /etc/bash.bashrc
cat >> /etc/bash.bashrc << 'EOF'
# >>> OTT >>>
# only in CORE nodes that are in the active config (the id comes from the node's IPs)
if [ -n "$PS1" ] && [ -x /opt/ott/run_node.sh ] && OTT_ID=$(/opt/ott/run_node.sh id) && [ -n "$OTT_ID" ]; then
  # display for the video window ('watch'): use WSLg's when the console has none
  if [ -z "${DISPLAY:-}" ] && [ -S /tmp/.X11-unix/X0 ]; then export DISPLAY=:0; fi
  # 'kill' with no arguments (or 'kill clean') kills the OTT node; with arguments it is the normal kill
  kill() {
    if [ $# -eq 0 ] || [ "$1" = clean ]; then
      /opt/ott/run_node.sh kill "$@"
    else
      builtin kill "$@"
    fi
  }
  if [ -z "$OTT_TAIL" ]; then
    export OTT_TAIL=1
    if [ -f "/tmp/ott_$OTT_ID.cmd" ]; then
      echo "== $OTT_ID: start command =="
      cat "/tmp/ott_$OTT_ID.cmd"
      history -s "$(cat /tmp/ott_$OTT_ID.cmd)"
      echo "== startup (registration, neighbors) =="
      grep -E "starting|listening|registered|neighbors|connecting to|waiting for|warning" "/tmp/ott_$OTT_ID.log" | head -n 12
      echo "== live log (PING/VIDEO lines hidden: 'logs on' shows them; 'commands' lists the commands) =="
    fi
    tail -n 0 -F "/tmp/ott_$OTT_ID.log" 2>/dev/null | /opt/ott/run_node.sh logfilter &
    trap 'builtin kill $(jobs -p) 2>/dev/null' EXIT
  fi
fi
# <<< OTT <<<
EOF

echo "deployed to $TARGET, code version: $(python3 -B "$TARGET"/ott.py --version)"