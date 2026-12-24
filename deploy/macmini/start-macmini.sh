#!/bin/bash
# 海鱼工作台 · Mac mini 一键启动
# 环境变量：HAIYU_BIND_HOST(默认127.0.0.1) HAIYU_PORT(默认8000) HAIYU_DATA_DIR(默认~/haiyu-data)
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"

# 让服务能找到本机 AI CLI（Homebrew / npm / volta / nvm）
for d in /opt/homebrew/bin /opt/homebrew/sbin /usr/local/bin "$HOME/.local/bin" "$HOME/.npm-global/bin" "$HOME/.volta/bin" "$HOME/bin"; do
  [ -d "$d" ] && case ":$PATH:" in *":$d:"*) ;; *) PATH="$d:$PATH" ;; esac
done
export PATH

HOST="${HAIYU_BIND_HOST:-127.0.0.1}"
PORT="${HAIYU_PORT:-8000}"
DATA_DIR="${HAIYU_DATA_DIR:-$HOME/haiyu-data}"

case "$HOST" in
  127.0.0.1|localhost|::1) ;;
  *)
    echo "拒绝启动：HAIYU_BIND_HOST=$HOST。本机模式接口无鉴权，严禁绑定 0.0.0.0/局域网/公网地址。" >&2
    echo "请保持 127.0.0.1，并通过 SSH 端口转发（ssh -L 8000:127.0.0.1:8000）或带鉴权的本机反向代理访问本机 127.0.0.1:$PORT。" >&2
    exit 1
    ;;
esac

PYBIN="$(command -v python3 || true)"
if [ -z "$PYBIN" ] || ! "$PYBIN" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)'; then
  echo "需要 Python 3.11+（可执行：brew install python@3.12）" >&2
  exit 1
fi

if [ ! -d ".venv" ]; then
  echo "创建虚拟环境 .venv ..."
  "$PYBIN" -m venv .venv
fi
# shellcheck disable=SC1091
source .venv/bin/activate

# 依赖仅在 requirements.txt 变化时重装
STAMP=".venv/.requirements.sha"
CUR="$(shasum requirements.txt | awk '{print $1}')"
if [ ! -f "$STAMP" ] || [ "$(cat "$STAMP")" != "$CUR" ]; then
  echo "安装 Python 依赖 ..."
  python -m pip install -q --upgrade pip
  python -m pip install -q -r requirements.txt
  echo "$CUR" > "$STAMP"
fi

if [ ! -f "frontend/dist/index.html" ]; then
  if command -v npm >/dev/null 2>&1; then
    (cd frontend && npm install && npm run build)
  else
    echo "缺少 frontend/dist 且未安装 npm，请先构建前端。" >&2
    exit 1
  fi
fi

mkdir -p "$DATA_DIR"
chmod 700 "$DATA_DIR"
export WORKBENCH_DATA_DIR="$DATA_DIR"
export WORKBENCH_NO_BROWSER=1
export PYTHONPATH="$ROOT/backend"

echo "海鱼工作台启动：http://$HOST:$PORT  数据目录：$DATA_DIR"
exec python -m uvicorn app.main:app --app-dir "$ROOT/backend" --host "$HOST" --port "$PORT" --log-level info
