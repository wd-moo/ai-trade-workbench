from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest

_TMP = tempfile.mkdtemp(prefix="workbench-m1-")
os.environ["WORKBENCH_DATA_DIR"] = _TMP
os.environ["WORKBENCH_NO_BROWSER"] = "1"
os.environ["HAIYU_SKIP_SHELL_HYDRATION"] = "1"
os.environ["HAIYU_FETCH_DELAY_SECONDS"] = "0"


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    monkeypatch.setenv("WORKBENCH_DATA_DIR", str(data_dir))
    monkeypatch.setenv("WORKBENCH_NO_BROWSER", "1")

    from app.bootstrap import bootstrap
    from app.db import init_db
    from app.services.ai.templates import seed_prompt_templates
    from app.services.settings_store import seed_default_settings

    init_db()
    seed_default_settings()
    seed_prompt_templates()
    bootstrap()

    from fastapi.testclient import TestClient
    from app.main import app

    with TestClient(app) as test_client:
        yield test_client
