#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"

echo "=============================================="
echo " 中小外贸企业 AI 获客工作台  本地启动 (macOS)"
echo "=============================================="

if ! command -v python3 >/dev/null 2>&1; then
  echo "未找到 python3。请先安装 Python 3.11 或更高版本。"
  read -r -p "按回车键退出..."
  exit 1
fi

PY_VER="$(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
python3 -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)' || {
  echo "当前 Python 版本为 ${PY_VER}，需要 3.11+。"
  read -r -p "按回车键退出..."
  exit 1
}

if [ ! -d ".venv" ]; then
  echo "首次启动：创建虚拟环境..."
  python3 -m venv .venv
fi
# shellcheck disable=SC1091
source .venv/bin/activate

echo "检查并安装 Python 依赖..."
python -m pip install -q --upgrade pip
python -m pip install -q -r requirements.txt

if [ ! -f "frontend/dist/index.html" ]; then
  if ! command -v npm >/dev/null 2>&1; then
    echo "未找到前端构建产物，且本机没有 npm。"
    echo "请安装 Node.js 18+ 后重新双击 start.command，或先在 frontend 目录执行 npm install && npm run build。"
    read -r -p "按回车键退出..."
    exit 1
  fi
  echo "首次启动：构建前端..."
  (cd frontend && npm install && npm run build)
fi

export PYTHONPATH="$(pwd)/backend"
echo "正在启动本地服务（仅监听 127.0.0.1）..."
python backend/run.py
