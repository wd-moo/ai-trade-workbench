#!/bin/bash
# 海鱼工作台 · Mac mini 固定化一键安装 / 更新 / 平滑重启脚本
# 用法：
#   bash deploy/macmini/install-or-update.sh                  # 默认 git pull --ff-only origin main 后按需装依赖并重启验证
#   bash deploy/macmini/install-or-update.sh --bundle <path>  # 从离线 git bundle 校验并快进合并后重启验证
#   bash deploy/macmini/install-or-update.sh --skip-git       # 仅校验环境/依赖并平滑重启（不拉取 git）
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"

for d in /opt/homebrew/bin /opt/homebrew/sbin /usr/local/bin "$HOME/.local/bin" "$HOME/.npm-global/bin" "$HOME/.volta/bin" "$HOME/bin"; do
  if [ -d "$d" ]; then
    case ":$PATH:" in
      *":$d:"*) ;;
      *) PATH="$d:$PATH" ;;
    esac
  fi
done
export PATH

usage() {
  cat <<'EOF'
用法：
  install-or-update.sh [--bundle <bundle文件路径>] [--skip-git] [--no-restart]

选项：
  --bundle <path>   从离线 git bundle 文件校验并执行 --ff-only 快进更新
  --skip-git        跳过 git 更新，仅维护 Python 虚拟环境/依赖并重启服务
  --no-restart      仅完成代码与依赖准备，不启动/重启后台服务
  -h, --help        显示本帮助
EOF
}

MODE="pull"
BUNDLE_RAW=""
DO_RESTART=1

while [ "$#" -gt 0 ]; do
  case "$1" in
    --bundle)
      if [ "$#" -lt 2 ] || [ -z "${2:-}" ]; then
        echo "错误：--bundle 需要提供 bundle 文件路径。" >&2
        exit 2
      fi
      MODE="bundle"
      BUNDLE_RAW="$2"
      shift 2
      ;;
    --bundle=*)
      MODE="bundle"
      BUNDLE_RAW="${1#--bundle=}"
      if [ -z "$BUNDLE_RAW" ]; then
        echo "错误：--bundle 需要提供 bundle 文件路径。" >&2
        exit 2
      fi
      shift
      ;;
    --skip-git)
      MODE="skip"
      shift
      ;;
    --no-restart)
      DO_RESTART=0
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "未知参数：$1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

HOST="${HAIYU_BIND_HOST:-127.0.0.1}"
PORT="${HAIYU_PORT:-8000}"
DATA_DIR="${HAIYU_DATA_DIR:-$HOME/haiyu-data}"
LAUNCHD_LABEL="${HAIYU_LAUNCHD_LABEL:-com.haiyu.workbench}"
PLIST_PATH="${HAIYU_LAUNCHD_PLIST:-$HOME/Library/LaunchAgents/${LAUNCHD_LABEL}.plist}"

case "$HOST" in
  127.0.0.1|localhost|::1) ;;
  *)
    echo "安全拦截：HAIYU_BIND_HOST=${HOST}。严禁绑定 0.0.0.0 或非回环地址，只允许 127.0.0.1 / localhost / ::1。" >&2
    exit 1
    ;;
esac

case "$PORT" in
  ''|*[!0-9]*)
    echo "错误：HAIYU_PORT 必须是 1-65535 的数字端口。" >&2
    exit 1
    ;;
esac
if [ "$PORT" -lt 1 ] || [ "$PORT" -gt 65535 ]; then
  echo "错误：HAIYU_PORT 超出 1-65535 范围。" >&2
  exit 1
fi

case "$DATA_DIR" in
  *$'\n'*|*$'\r'*)
    echo "错误：HAIYU_DATA_DIR 含有非法控制字符。" >&2
    exit 1
    ;;
esac

resolve_bundle_path() {
  local raw="$1"
  case "$raw" in
    -*|*$'\n'*|*$'\r'*)
      echo "错误：非法的 bundle 文件路径：$raw" >&2
      return 1
      ;;
  esac
  local dir_part base_part abs_dir
  dir_part="$(dirname -- "$raw")"
  base_part="$(basename -- "$raw")"
  if [ ! -d "$dir_part" ]; then
    echo "错误：bundle 所在目录不存在：$dir_part" >&2
    return 1
  fi
  abs_dir="$(cd -- "$dir_part" && pwd)"
  local full="${abs_dir}/${base_part}"
  if [ ! -f "$full" ] || [ ! -r "$full" ]; then
    echo "错误：bundle 文件不存在或不可读：$full" >&2
    return 1
  fi
  printf '%s\n' "$full"
}

BUNDLE_PATH=""
if [ "$MODE" = "bundle" ]; then
  BUNDLE_PATH="$(resolve_bundle_path "$BUNDLE_RAW")"
fi

cd "$ROOT"

# 1. 代码更新（git pull --ff-only origin main 或 --bundle 离线快进更新）
if [ "$MODE" = "pull" ]; then
  echo "==> 拉取远端最新代码（git pull --ff-only origin main）..."
  git pull --ff-only origin main
elif [ "$MODE" = "bundle" ]; then
  echo "==> 校验离线更新包：$BUNDLE_PATH"
  git bundle verify -- "$BUNDLE_PATH"
  BUNDLE_REF="$(
    git bundle list-heads -- "$BUNDLE_PATH" | awk '
      $2 == "HEAD" { found = "HEAD"; exit }
      $2 == "refs/heads/main" { found = "refs/heads/main" }
      !first && $2 != "" { first = $2 }
      END {
        if (found != "") print found;
        else if (first != "") print first;
      }
    '
  )"
  if [ -z "$BUNDLE_REF" ]; then
    echo "错误：无法从 bundle 中识别可合并引用。" >&2
    exit 1
  fi
  echo "==> 从 bundle 获取引用 $BUNDLE_REF 并执行快进合并（--ff-only）..."
  git fetch -- "$BUNDLE_PATH" "$BUNDLE_REF"
  git merge --ff-only FETCH_HEAD
else
  echo "==> 已跳过 git 更新（--skip-git）"
fi

# 2. 自动探测 Python 3.11+（彻底规避 macOS /usr/bin/python3 3.9）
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
  echo "错误：未找到 Python 3.11+。请先在 Mac mini 安装 Homebrew Python：brew install python@3.12" >&2
  exit 1
fi

if [ ! -d "$ROOT/.venv" ] || ! is_py311_plus "$ROOT/.venv/bin/python"; then
  if [ -d "$ROOT/.venv" ]; then
    echo "==> 重建低于 3.11 的旧虚拟环境 .venv（使用 ${PYBIN}）..."
    rm -rf "$ROOT/.venv"
  else
    echo "==> 创建虚拟环境 .venv（使用 ${PYBIN}）..."
  fi
  "$PYBIN" -m venv "$ROOT/.venv"
fi

VENV_PY="$ROOT/.venv/bin/python"
PY_VER="$("$VENV_PY" -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}")')"
echo "==> 使用 Python $PY_VER ($VENV_PY)"

# 3. 仅当 requirements.txt 变化时更新依赖
STAMP="$ROOT/.venv/.requirements.sha"
CUR_SHA="$("$VENV_PY" - "$ROOT/requirements.txt" <<'PY'
import hashlib, pathlib, sys
print(hashlib.sha256(pathlib.Path(sys.argv[1]).read_bytes()).hexdigest())
PY
)"

if [ ! -f "$STAMP" ] || [ "$(cat "$STAMP")" != "$CUR_SHA" ]; then
  echo "==> requirements.txt 发生变化，正在更新 Python 依赖 ..."
  "$VENV_PY" -m pip install -q --upgrade pip
  "$VENV_PY" -m pip install -q -r "$ROOT/requirements.txt"
  printf '%s\n' "$CUR_SHA" > "$STAMP"
else
  echo "==> requirements.txt 未变化，跳过 pip 依赖安装。"
fi

# 4. 确保前端静态产物就绪
if [ ! -f "$ROOT/frontend/dist/index.html" ]; then
  if command -v npm >/dev/null 2>&1; then
    echo "==> 构建前端静态产物 ..."
    (cd "$ROOT/frontend" && npm install && npm run build)
  else
    echo "错误：缺少 frontend/dist/index.html 且未安装 npm。" >&2
    exit 1
  fi
fi

mkdir -p "$DATA_DIR" "$DATA_DIR/logs"
chmod 700 "$DATA_DIR" "$DATA_DIR/logs"

COMMIT_HASH="$(git -C "$ROOT" rev-parse --short HEAD 2>/dev/null || echo "unknown")"

if [ "$DO_RESTART" -eq 0 ]; then
  echo "==> 安装/更新准备完成（--no-restart），当前 commit：$COMMIT_HASH"
  exit 0
fi

# 5. 平滑重启服务（优先兼容 macOS LaunchAgent，未配置时平滑管理后台进程）
PID_FILE="$DATA_DIR/haiyu-workbench.pid"
LOG_FILE="$DATA_DIR/logs/haiyu-workbench.log"

stop_bg_process() {
  local pid="$1"
  if [ -z "$pid" ] || ! kill -0 "$pid" 2>/dev/null; then
    return 0
  fi
  local cmdline=""
  cmdline="$(ps -p "$pid" -o command= 2>/dev/null || true)"
  case "$cmdline" in
    *app.main:app*|*start-macmini.sh*|*uvicorn*)
      echo "==> 正在平滑停止旧后台进程 (PID=$pid) ..."
      kill -TERM "$pid" 2>/dev/null || true
      local i=0
      while [ "$i" -lt 20 ] && kill -0 "$pid" 2>/dev/null; do
        sleep 0.3
        i=$((i + 1))
      done
      if kill -0 "$pid" 2>/dev/null; then
        kill -KILL "$pid" 2>/dev/null || true
      fi
      ;;
  esac
}

UID_NUM="$(id -u)"
USED_LAUNCHD=0
if command -v launchctl >/dev/null 2>&1; then
  if launchctl print "gui/${UID_NUM}/${LAUNCHD_LABEL}" >/dev/null 2>&1; then
    echo "==> 通过 LaunchAgent 平滑重启服务 (${LAUNCHD_LABEL}) ..."
    launchctl kickstart -k "gui/${UID_NUM}/${LAUNCHD_LABEL}"
    USED_LAUNCHD=1
  elif [ -f "$PLIST_PATH" ]; then
    echo "==> 载入并启动 LaunchAgent ($PLIST_PATH) ..."
    launchctl bootstrap "gui/${UID_NUM}" "$PLIST_PATH" >/dev/null 2>&1 || true
    launchctl kickstart -k "gui/${UID_NUM}/${LAUNCHD_LABEL}"
    USED_LAUNCHD=1
  fi
fi

if [ "$USED_LAUNCHD" -eq 0 ]; then
  if [ -f "$PID_FILE" ]; then
    OLD_PID="$(tr -cd '0-9' < "$PID_FILE")"
    stop_bg_process "$OLD_PID"
    rm -f "$PID_FILE"
  fi
  if command -v lsof >/dev/null 2>&1; then
    for listen_pid in $(lsof -tiTCP:"$PORT" -sTCP:LISTEN 2>/dev/null || true); do
      stop_bg_process "$listen_pid"
    done
  fi
  echo "==> 启动后台服务进程（日志：${LOG_FILE}）..."
  HAIYU_BIND_HOST="$HOST" HAIYU_PORT="$PORT" HAIYU_DATA_DIR="$DATA_DIR" \
    nohup /bin/bash "$ROOT/deploy/macmini/start-macmini.sh" >> "$LOG_FILE" 2>&1 < /dev/null &
  NEW_PID="$!"
  printf '%s\n' "$NEW_PID" > "$PID_FILE"
fi

# 6. 轮询健康检查接口验证启动成功
if [ "$HOST" = "::1" ]; then
  HEALTH_HOST="[::1]"
elif [ "$HOST" = "localhost" ]; then
  HEALTH_HOST="localhost"
else
  HEALTH_HOST="127.0.0.1"
fi
HEALTH_URL="http://${HEALTH_HOST}:${PORT}/api/v1/health"
check_health() {
  "$VENV_PY" - "$HEALTH_URL" <<'PY' >/dev/null 2>&1
import json, sys, urllib.request
with urllib.request.urlopen(sys.argv[1], timeout=2.0) as resp:
    if resp.status != 200:
        raise SystemExit(1)
    body = json.loads(resp.read().decode("utf-8"))
    raise SystemExit(0 if body.get("ok") is True else 1)
PY
}

echo "==> 等待健康检查就绪：$HEALTH_URL"
ATTEMPTS=0
MAX_ATTEMPTS="${HAIYU_HEALTH_ATTEMPTS:-30}"
until check_health; do
  ATTEMPTS=$((ATTEMPTS + 1))
  if [ "$ATTEMPTS" -ge "$MAX_ATTEMPTS" ]; then
    echo "错误：服务在超时时间内未通过健康检查（${HEALTH_URL}）。" >&2
    if [ -f "$LOG_FILE" ]; then
      echo "--- 最近日志 ($LOG_FILE) ---" >&2
      tail -n 30 "$LOG_FILE" >&2 || true
    fi
    exit 1
  fi
  sleep 0.5
done

DISPLAY_HOST="$HOST"
if [ "$DISPLAY_HOST" = "::1" ]; then
  ACCESS_URL="http://[::1]:${PORT}"
else
  ACCESS_URL="http://${DISPLAY_HOST}:${PORT}"
fi

echo "=========================================="
echo "海鱼工作台已完成安装/更新并通过健康检查"
echo "当前版本 commit : $COMMIT_HASH"
echo "本机访问地址    : $ACCESS_URL"
echo "健康检查地址    : $HEALTH_URL"
echo "数据目录        : $DATA_DIR"
echo "=========================================="
