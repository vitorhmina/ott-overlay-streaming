#!/bin/bash
# Run inside a CORE node terminal:  /opt/ott/run_node.sh --id O1 --connect 10.0.0.1
# Always runs the deployed copy, never a copy in your home directory.
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec python3 -B "$DIR/ott.py" "$@"
