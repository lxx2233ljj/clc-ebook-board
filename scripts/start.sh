#!/usr/bin/env bash
# 直接启动（不使用 Docker）。适用于开发机或已装好 Python 3.10+ 的环境。
#
# 用法：
#   scripts/start.sh              # 监听 0.0.0.0:8090
#   PORT=9000 scripts/start.sh    # 指定端口
#   DATA_DIR=/mnt/data scripts/start.sh
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PORT="${PORT:-8090}"
HOST="${HOST:-0.0.0.0}"

cd "$ROOT/backend"

if ! python3 -c "import fastapi, uvicorn, yaml" >/dev/null 2>&1; then
  echo "缺少依赖，正在安装…"
  python3 -m pip install -r requirements.txt
fi

echo "启动电子书看板： http://${HOST}:${PORT}"
exec python3 -m uvicorn app.main:app --host "$HOST" --port "$PORT"
