#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p data
PY="python3"
[ -x ".venv/bin/python" ] && PY=".venv/bin/python"
nohup "$PY" main.py --headless "$@" > data/server.log 2>&1 &
echo "streamdropminer arka planda baslatildi (PID: $!). Gunluk: data/server.log"
