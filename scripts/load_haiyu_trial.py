"""把已跑完的宝洋试跑数据库加载到本地 data/workbench.db。"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.config import data_dir, db_path  # noqa: E402
from app.db import init_db  # noqa: E402


def main() -> None:
    snapshot = ROOT / "seed" / "haiyu-trial.db"
    if not snapshot.exists():
        raise SystemExit("找不到 seed/haiyu-trial.db，请先运行 scripts/run_haiyu_trial.py")
    data_dir()
    target = db_path()
    for suffix in ("-wal", "-shm"):
        extra = Path(str(target) + suffix)
        if extra.exists():
            extra.unlink()
    shutil.copy2(snapshot, target)
    init_db()
    print(f"已加载试跑数据：{target}")


if __name__ == "__main__":
    main()
