"""运行时路径与默认配置。"""

from __future__ import annotations

import logging
import os
import uuid
from pathlib import Path

APP_NAME = "海鱼外贸数字员工工作台"
APP_VERSION = "0.2.0-haiyu-a"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765
PORT_SCAN_LIMIT = 50
TMP_DATA_DIR = Path("/tmp/haiyu-workbench-data")

# backend/app/config.py → 仓库根目录
REPO_ROOT = Path(__file__).resolve().parents[2]
SEED_DIR = REPO_ROOT / "seed"
FRONTEND_DIST = REPO_ROOT / "frontend" / "dist"
BAOYANG_SEED_PATH = SEED_DIR / "baoyang.json"
TUMBLER_SEED_PATH = SEED_DIR / "tumbler.json"

logger = logging.getLogger(__name__)
_DATA_DIR_EPHEMERAL = False
_FALLBACK_WARNED = False


def published_host() -> bool:
    return bool(os.environ.get("CURSOR_APP_ID", "").strip() or os.environ.get("VERCEL", "").strip())


def _writable_dir(path: Path) -> bool:
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / f".write_probe.{uuid.uuid4().hex}"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        return True
    except OSError:
        return False


def _chmod(path: Path, mode: int) -> None:
    try:
        path.chmod(mode)
    except OSError:
        pass


def harden_data_permissions(directory: Path | None = None) -> None:
    path = directory or data_dir()
    _chmod(path, 0o700)
    for name in ("workbench.db", "workbench.db-wal", "workbench.db-shm", "settings.local.json"):
        target = path / name
        if target.exists():
            _chmod(target, 0o600)


def data_dir_ephemeral() -> bool:
    data_dir()
    return _DATA_DIR_EPHEMERAL


def data_dir() -> Path:
    global _DATA_DIR_EPHEMERAL, _FALLBACK_WARNED
    override = os.environ.get("WORKBENCH_DATA_DIR")
    if override:
        path = Path(override)
        _DATA_DIR_EPHEMERAL = False
    else:
        path = REPO_ROOT / "data"
        fallback = published_host() or not _writable_dir(path)
        if fallback and not _writable_dir(path):
            path = TMP_DATA_DIR
            _DATA_DIR_EPHEMERAL = True
            if not _FALLBACK_WARNED:
                logger.warning(
                    "数据目录不可写，已回退到临时目录 %s。重启后数据会丢失。请设置 WORKBENCH_DATA_DIR 指向持久存储。",
                    path,
                )
                _FALLBACK_WARNED = True
        elif published_host():
            _DATA_DIR_EPHEMERAL = True
            if not _FALLBACK_WARNED:
                logger.warning(
                    "发布环境未配置 WORKBENCH_DATA_DIR。当前数据目录在重启后可能丢失。"
                )
                _FALLBACK_WARNED = True
        else:
            _DATA_DIR_EPHEMERAL = False
    path.mkdir(parents=True, exist_ok=True)
    _chmod(path, 0o700)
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
    _chmod(path, 0o700)
    return path
