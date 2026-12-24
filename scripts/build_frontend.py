"""发布构建：安装前端依赖并生成 frontend/dist。"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"


def main() -> None:
    npm = shutil.which("npm")
    if npm is None:
        if (FRONTEND / "dist" / "index.html").exists():
            print("npm 不可用，沿用已有 frontend/dist")
            return
        raise SystemExit("找不到 npm，且 frontend/dist 尚未构建")
    subprocess.check_call([npm, "install"], cwd=FRONTEND)
    subprocess.check_call([npm, "run", "build"], cwd=FRONTEND)
    if not (FRONTEND / "dist" / "index.html").exists():
        raise SystemExit("前端构建完成，但缺少 frontend/dist/index.html")


if __name__ == "__main__":
    sys.exit(main())
