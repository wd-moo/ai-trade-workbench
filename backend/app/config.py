"""运行时路径与默认配置。"""

from __future__ import annotations

import os
import threading
from pathlib import Path

APP_NAME = "海鱼外贸数字员工工作台"
APP_VERSION = "0.2.0-haiyu-a"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765
PORT_SCAN_LIMIT = 50

# backend/app/config.py → 仓库根目录
REPO_ROOT = Path(__file__).resolve().parents[2]
SEED_DIR = REPO_ROOT / "seed"
FRONTEND_DIST = REPO_ROOT / "frontend" / "dist"
BAOYANG_SEED_PATH = SEED_DIR / "baoyang.json"


def _writable_dir(path: Path) -> bool:
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / f".write_probe.{os.getpid()}.{threading.get_ident()}"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        return True
    except OSError:
        return False


def data_dir() -> Path:
    override = os.environ.get("WORKBENCH_DATA_DIR")
    if override:
        path = Path(override)
    else:
        path = REPO_ROOT / "data"
        if not _writable_dir(path):
            path = Path("/tmp/haiyu-workbench-data")
    path.mkdir(parents=True, exist_ok=True)
    return path


def db_path() -> Path:
    return data_dir() / "workbench.db"


def settings_local_path() -> Path:
    return data_dir() / "settings.local.json"


def runtime_path() -> Path:
    return data_dir() / "runtime.json"


def backups_dir() -> Path:
    path = data_dir() / "backups"
    path.mkdir(parents=True, exist_ok=True)
    return path
