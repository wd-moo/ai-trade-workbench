#!/bin/bash
# 海鱼工作台 · Mac mini 一键启动
# 环境变量：HAIYU_BIND_HOST(默认127.0.0.1) HAIYU_PORT(默认8000) HAIYU_DATA_DIR(默认~/haiyu-data)
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"

# 让服务能找到本机 AI CLI 与 Homebrew Python（Homebrew / npm / volta / local bin）
for d in /opt/homebrew/bin /opt/homebrew/sbin /usr/local/bin "$HOME/.local/bin" "$HOME/.npm-global/bin" "$HOME/.volta/bin" "$HOME/bin"; do
  if [ -d "$d" ]; then
    case ":$PATH:" in
      *":$d:"*) ;;
      *) PATH="$d:$PATH" ;;
    esac
  fi
done
export PATH

HOST="${HAIYU_BIND_HOST:-127.0.0.1}"
PORT="${HAIYU_PORT:-8000}"
DATA_DIR="${HAIYU_DATA_DIR:-$HOME/haiyu-data}"

case "$HOST" in
  127.0.0.1|localhost|::1) ;;
  *)
    echo "拒绝启动：HAIYU_BIND_HOST=${HOST}。本机模式接口无鉴权，严禁绑定 0.0.0.0/局域网/公网地址。" >&2
    echo "请保持 127.0.0.1，并通过 SSH 端口转发（ssh -L 8000:127.0.0.1:8000）或带鉴权的本机反向代理访问本机 127.0.0.1:${PORT}。" >&2
    exit 1
    ;;
esac

case "$PORT" in
  ''|*[!0-9]*)
    echo "拒绝启动：HAIYU_PORT 必须是 1-65535 的数字端口。" >&2
    exit 1
    ;;
esac
if [ "$PORT" -lt 1 ] || [ "$PORT" -gt 65535 ]; then
  echo "拒绝启动：HAIYU_PORT 超出 1-65535 范围。" >&2
  exit 1
fi

is_py311_plus() {
  local bin="$1"
  [ -n "$bin" ] && [ -x "$bin" ] && "$bin" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)' >/dev/null 2>&1
}

detect_python311() {
  if [ -n "${HAIYU_PYTHON:-}" ]; then
    if is_py311_plus "$HAIYU_PYTHON"; then
      printf '%s\n' "$HAIYU_PYTHON"
      return 0
    fi
    echo "指定的 HAIYU_PYTHON 不可执行或版本低于 Python 3.11：$HAIYU_PYTHON" >&2
    return 1
  fi

  local cand
  for cand in \
    "$ROOT/.venv/bin/python" \
    "/opt/homebrew/bin/python3.12" \
    "/opt/homebrew/bin/python3.11" \
    "/usr/local/bin/python3.12" \
    "/usr/local/bin/python3.11" \
    "/opt/homebrew/bin/python3" \
    "/usr/local/bin/python3" \
    "$(command -v python3.12 2>/dev/null || true)" \
    "$(command -v python3.11 2>/dev/null || true)" \
    "$(command -v python3 2>/dev/null || true)"
  do
    if is_py311_plus "$cand"; then
      printf '%s\n' "$cand"
      return 0
    fi
  done
  return 1
}

PYBIN="$(detect_python311 || true)"
if [ -z "$PYBIN" ]; then
  echo "未检测到 Python 3.11+（macOS 自带 /usr/bin/python3 3.9 不可用；请先执行：brew install python@3.12）" >&2
  exit 1
fi

if [ ! -d "$ROOT/.venv" ] || ! is_py311_plus "$ROOT/.venv/bin/python"; then
  if [ -d "$ROOT/.venv" ]; then
    echo "检测到旧虚拟环境 Python 版本低于 3.11，正在使用 $PYBIN 重建 .venv ..."
    rm -rf "$ROOT/.venv"
  else
    echo "创建虚拟环境 .venv（使用 ${PYBIN}）..."
  fi
  "$PYBIN" -m venv "$ROOT/.venv"
fi

VENV_PY="$ROOT/.venv/bin/python"

compute_req_sha() {
  "$VENV_PY" - "$ROOT/requirements.txt" <<'PY'
import hashlib, pathlib, sys
p = pathlib.Path(sys.argv[1])
print(hashlib.sha256(p.read_bytes()).hexdigest())
PY
}

# 依赖仅在 requirements.txt 变化时重装
STAMP="$ROOT/.venv/.requirements.sha"
CUR="$(compute_req_sha)"
if [ ! -f "$STAMP" ] || [ "$(cat "$STAMP")" != "$CUR" ]; then
  echo "检测到 requirements.txt 变更，安装/更新 Python 依赖 ..."
  "$VENV_PY" -m pip install -q --upgrade pip
  "$VENV_PY" -m pip install -q -r "$ROOT/requirements.txt"
  printf '%s\n' "$CUR" > "$STAMP"
fi

if [ ! -f "$ROOT/frontend/dist/index.html" ]; then
  if command -v npm >/dev/null 2>&1; then
    (cd "$ROOT/frontend" && npm install && npm run build)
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

COMMIT_SHORT="$(git -C "$ROOT" rev-parse --short HEAD 2>/dev/null || echo "unknown")"
if [ "$HOST" = "::1" ]; then
  DISPLAY_URL="http://[::1]:$PORT"
else
  DISPLAY_URL="http://$HOST:$PORT"
fi
echo "海鱼工作台启动：$DISPLAY_URL  commit：$COMMIT_SHORT  数据目录：$DATA_DIR"
exec "$VENV_PY" -m uvicorn app.main:app --app-dir "$ROOT/backend" --host "$HOST" --port "$PORT" --log-level info
