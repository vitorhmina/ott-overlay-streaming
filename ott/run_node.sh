#!/bin/bash
# Corre a cópia instalada pelo deploy.sh. Ex: /opt/ott/run_node.sh --id O1 --connect 10.0.10.10
DIR="$(cd "$(dirname "$0")" && pwd)"
exec python3 -B "$DIR/ott.py" "$@"
