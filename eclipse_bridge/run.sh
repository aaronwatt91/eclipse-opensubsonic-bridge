#!/bin/sh
set -e

OPTIONS_FILE="/data/options.json"
if [ -f "$OPTIONS_FILE" ]; then
  export BRIDGE_OPTIONS_FILE="$OPTIONS_FILE"
fi

exec python3 /app/server.py
