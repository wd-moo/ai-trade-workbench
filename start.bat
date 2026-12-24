@echo off
setlocal EnableExtensions
cd /d "%~dp0"

echo ==============================================
echo  中小外贸企业 AI 获客工作台  本地启动 (Windows)
echo ==============================================

where python >nul 2>nul
if errorlevel 1 (
  echo 未找到 python。请先安装 Python 3.11 或更高版本，并勾选 Add to PATH。
  pause
  exit /b 1
)

python -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)"
if errorlevel 1 (
  echo 当前 Python 版本过低，需要 3.11+。
  pause
  exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
  echo 首次启动：创建虚拟环境...
  python -m venv .venv
)

call ".venv\Scripts\activate.bat"
echo 检查并安装 Python 依赖...
python -m pip install -q --upgrade pip
python -m pip install -q -r requirements.txt

if not exist "frontend\dist\index.html" (
  where npm >nul 2>nul
  if errorlevel 1 (
    echo 未找到前端构建产物，且本机没有 npm。
    echo 请安装 Node.js 18+ 后重新双击 start.bat，或先在 frontend 目录执行 npm install ^&^& npm run build。
    pause
    exit /b 1
  )
  echo 首次启动：构建前端...
  pushd frontend
  call npm install
  call npm run build
  popd
)

set PYTHONPATH=%cd%\backend
echo 正在启动本地服务（仅监听 127.0.0.1）...
python backend\run.py
pause
