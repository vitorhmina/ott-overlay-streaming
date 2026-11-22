#!/bin/bash
# One-time setup of the machine that runs CORE (Ubuntu / WSL): installs what the nodes
# need and checks the environment. Safe to run again.
# Usage: sudo bash setup.sh
set -uo pipefail
[ "$(id -u)" = 0 ] || { echo "run with sudo: sudo bash setup.sh"; exit 1; }

echo "== installing packages"
apt-get update -qq
# python3-tk, python3-pil, python3-pil.imagetk: the video window ('watch')
# python3-pyflakes: lets deploy.sh catch undefined names before deploying
apt-get install -y -qq python3 python3-tk python3-pil python3-pil.imagetk python3-pyflakes \
  || { echo "apt-get failed"; exit 1; }

echo "== checks"
ok=1
check() {            # check DESCRIPTION COMMAND...
  if "${@:2}" >/dev/null 2>&1; then echo "  OK    $1"; else echo "  FAIL  $1"; ok=0; fi
}
check "Python 3.8 or newer" python3 -c "import sys; assert sys.version_info >= (3, 8)"
check "video window libraries (tkinter, Pillow ImageTk)" python3 -c "import tkinter; from PIL import Image, ImageTk"
check "pyflakes" python3 -m pyflakes --version
check "CORE (vcmd)" command -v vcmd

if [ -S /tmp/.X11-unix/X0 ] || [ -n "${DISPLAY:-}" ]; then
  echo "  OK    display for the video window (WSLg/X11)"
else
  echo "  WARN  no display found: 'watch' will need --headless"
fi

if [ $ok = 1 ]; then
  echo "== ready: next run 'sudo bash deploy.sh'"
else
  echo "== some checks failed (see above)"
  exit 1
fi
