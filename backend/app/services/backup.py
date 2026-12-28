"""一键备份：导出 zip，默认不含 API Key。"""

from __future__ import annotations

import json
import zipfile
from io import BytesIO
from pathlib import Path

from ..config import db_path
from ..timeutil import now_iso
from .settings_store import (
    export_settings_without_secrets,
    get_api_key,
    get_hunter_key,
    get_robot_report_webhook_url,
    get_serper_api_key,
)


def build_backup_zip() -> tuple[bytes, str]:
    stamp = now_iso().replace(":", "").replace("+", "_")
    filename = f"workbench-backup-{stamp}.zip"
    buffer = BytesIO()
    db = db_path()
    settings_export = export_settings_without_secrets()
    secrets = [s for s in (get_api_key(), get_hunter_key(), get_serper_api_key(), get_robot_report_webhook_url()) if s]

    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        if db.exists():
            zf.write(db, arcname="workbench.db")
        zf.writestr(
            "settings.public.json",
            json.dumps(settings_export, ensure_ascii=False, indent=2),
        )
        zf.writestr(
            "BACKUP_README.txt",
            "本备份包含本地 SQLite 数据库与公开设置。\n"
            "默认不含 API Key / Hunter Key / Serper Key（settings.local.json 未打包）。\n"
            f"导出时间：{now_iso()}\n",
        )

    payload = buffer.getvalue()
    # 二次保险：备份字节中不得出现明文 Key
    for secret in secrets:
        if secret.encode("utf-8") in payload:
            raise RuntimeError("备份安全检查失败：检测到密钥材料，已中止导出")
    return payload, filename


def save_backup_copy(payload: bytes, filename: str) -> Path:
    from ..config import backups_dir

    path = backups_dir() / filename
    path.write_bytes(payload)
    return path
