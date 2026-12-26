"""用保洋档案和真实公开买家官网跑通海鱼 A 线，并保存试跑数据库。"""

from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
os.environ.setdefault("WORKBENCH_NO_BROWSER", "1")

from app.bootstrap import bootstrap  # noqa: E402
from app.config import data_dir, db_path  # noqa: E402
from app.services.pipeline.runner import parse_csv, run_pipeline  # noqa: E402
from app.services.seed import import_baoyang_seed  # noqa: E402


def main() -> None:
    bootstrap()
    profile = import_baoyang_seed(overwrite=True)["profile"]
    csv_path = ROOT / "seed" / "baoyang-buyers.csv"
    rows = parse_csv(csv_path.read_text(encoding="utf-8"))
    result = run_pipeline(int(profile["id"]), rows=rows, use_keyword_search=False, check_mx=True)
    stats_path = data_dir() / "haiyu-trial-stats.json"
    stats_path.write_text(json.dumps(result["stats"], ensure_ascii=False, indent=2), encoding="utf-8")
    snapshot = ROOT / "seed" / "haiyu-trial.db"
    shutil.copy2(db_path(), snapshot)
    print(json.dumps({"stats": result["stats"], "run_id": result["run"]["run_id"], "snapshot": str(snapshot)}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
