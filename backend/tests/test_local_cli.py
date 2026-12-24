"""本机 CLI 自动发现 / 安全调用 / API / local_cli 模式测试（全部使用假可执行脚本）。"""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path

import pytest

from app.services.ai import local_cli as lc

VALID_SOURCING = {
    "target_markets": [{"market": "United States", "priority": 1, "reason": "x"}],
    "buyer_types": ["regional importer/distributor"],
    "keywords": {"Inflatable swimming pool": ["inflatable pool importer"]},
    "hs_codes": [{"code": "9506.99", "applies_to": "pools", "status": "confirmed"}],
    "exclusion_rules": {"types": ["peer_factory"], "keywords": ["factory"], "self_names": ["Example Co"]},
}


def make_exec(path: Path, body: str) -> Path:
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


@pytest.fixture()
def fakebin(tmp_path, monkeypatch):
    d = tmp_path / "bin"
    d.mkdir()
    for cid in lc.CLI_IDS:
        make_exec(d / cid, 'if [ "$1" = "--version" ]; then echo "%s 1.2.3"; exit 0; fi\necho OK\n' % cid)
    monkeypatch.setenv("PATH", f"{d}:/usr/bin:/bin")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    return d


def test_discover_five_clis(fakebin):
    items = lc.discover_local_clis()
    assert [i["id"] for i in items] == ["gemini", "codex", "claude", "agy", "grok"]
    for i in items:
        assert i["found"] and i["path"].startswith(str(fakebin))
        assert i["version"] == f"{i['id']} 1.2.3"
        assert i["source"] == "PATH"


def test_discover_missing_and_common_dir(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / ".local/bin").mkdir(parents=True)
    make_exec(home / ".local/bin/grok", "echo grok 9\n")
    node_bin = home / ".nvm/versions/node/v20.0.0/bin"
    node_bin.mkdir(parents=True)
    make_exec(node_bin / "codex", "echo codex 1\n")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    items = {i["id"]: i for i in lc.discover_local_clis()}
    assert items["grok"]["found"] and items["grok"]["source"] == "common_dir"
    assert items["codex"]["found"]
    if not os.path.exists("/usr/local/bin/gemini") and not os.path.exists("/opt/homebrew/bin/gemini"):
        assert items["gemini"]["found"] is False


def test_custom_path_validation(tmp_path):
    good = make_exec(tmp_path / "mycli", "echo hi\n")
    assert lc.validate_custom_path(str(good)) == str(good)
    plain = tmp_path / "plain"
    plain.write_text("x")
    plain.chmod(0o644)
    bad = ["", "mycli", "./mycli", "relative/mycli", f"{good}; rm -rf /", f"{good} && ls", "$(whoami)",
           f"{good}|cat", str(tmp_path / "nope"), str(plain), str(tmp_path), f"{tmp_path}/../x"]
    for b in bad:
        with pytest.raises(ValueError):
            lc.validate_custom_path(b)
    with pytest.raises(ValueError):
        lc.sanitize_custom_paths({"evil": str(good)})


def test_custom_path_overrides_discovery(fakebin, tmp_path):
    mine = make_exec(tmp_path / "custom-gemini", 'echo "custom 7"\n')
    items = {i["id"]: i for i in lc.discover_local_clis({"gemini": str(mine)})}
    assert items["gemini"]["path"] == str(mine)
    assert items["gemini"]["source"] == "custom"
    assert items["gemini"]["version"] == "custom 7"


def test_run_cli_args_cwd_and_adapters(fakebin, tmp_path):
    log = tmp_path / "argv.log"
    for cid, prefix in [("gemini", "-p"), ("codex", "exec"), ("claude", "-p"), ("agy", "-p"), ("grok", "-p")]:
        make_exec(fakebin / cid, f'pwd > "{log}"\nprintf "%s\\n" "$@" >> "{log}"\necho OUT\n')
        out = lc.run_cli(cid, "hello world", model="m-1")
        assert out.strip() == "OUT"
        lines = log.read_text().splitlines()
        cwd = lines[0]
        assert "haiyu-cli-run-" in cwd and not os.path.exists(cwd)  # 独立临时目录且已清理
        args = lines[1:]
        assert args[0] == "--model" and args[1] == "m-1"
        assert args[2] == prefix and args[-1] == "hello world"


def test_run_cli_timeout_nonzero_and_errors(fakebin):
    make_exec(fakebin / "codex", "echo boom >&2\nexit 3\n")
    with pytest.raises(lc.LocalCliError, match="退出码 3"):
        lc.run_cli("codex", "x")
    make_exec(fakebin / "claude", "exit 0\n")
    with pytest.raises(lc.LocalCliError, match="空输出"):
        lc.run_cli("claude", "x")
    with pytest.raises(lc.LocalCliError):
        lc.run_cli("agy", "x", model="bad model; rm")
    with pytest.raises(lc.LocalCliError):
        lc.run_cli("nonexistent", "x")


def test_timeout_clamp_and_output_cap(fakebin, monkeypatch):
    assert lc.clamp_timeout(1) == 10 and lc.clamp_timeout(9999) == 300
    assert lc.clamp_timeout("abc") == 60
    monkeypatch.setattr(lc, "MAX_OUTPUT_BYTES", 100)
    make_exec(fakebin / "grok", 'yes aaaaaaaaaa | head -c 5000\n')
    assert len(lc.run_cli("grok", "x").encode()) <= 100


def test_timeout_kills(fakebin, monkeypatch):
    monkeypatch.setattr(lc, "MIN_TIMEOUT_SEC", 1)
    make_exec(fakebin / "gemini", "sleep 30\n")
    with pytest.raises(lc.LocalCliError, match="超时"):
        lc.run_cli("gemini", "x", timeout_sec=1)


def test_api_scan_and_probe(client, fakebin):
    r = client.get("/api/v1/settings/local-clis")
    assert r.status_code == 200
    items = r.json()["items"]
    assert len(items) == 5
    assert set(items[0]) >= {"id", "name", "command", "found", "path", "version", "source", "notes"}
    ok = client.post("/api/v1/settings/local-clis/test", json={"cli": "gemini"}).json()
    assert ok["ok"] is True and "OK" in ok["output"] and ok["elapsed_ms"] >= 0
    make_exec(fakebin / "codex", "exit 2\n")
    bad = client.post("/api/v1/settings/local-clis/test", json={"cli": "codex"})
    assert bad.status_code == 200 and bad.json()["ok"] is False and bad.json()["error"]
    assert client.post("/api/v1/settings/local-clis/test", json={"cli": "rm"}).status_code == 400


def test_settings_persist_and_validate(client, fakebin, tmp_path):
    mine = make_exec(tmp_path / "x", "echo 1\n")
    r = client.put("/api/v1/settings", json={
        "ai_mode": "local_cli", "local_cli_provider": "claude", "local_cli_model": "sonnet",
        "local_cli_timeout_sec": 5000, "local_cli_custom_paths": {"claude": str(mine)}})
    assert r.status_code == 200
    s = r.json()
    assert s["ai_mode"] == "local_cli" and s["local_cli_provider"] == "claude"
    assert s["local_cli_timeout_sec"] == 300 and s["local_cli_custom_paths"] == {"claude": str(mine)}
    assert client.put("/api/v1/settings", json={"local_cli_custom_paths": {"claude": "rel/x"}}).status_code == 400
    assert client.put("/api/v1/settings", json={"local_cli_custom_paths": {"claude": "/bin/sh;ls"}}).status_code == 400
    assert client.put("/api/v1/settings", json={"local_cli_provider": "bash"}).status_code == 400
    assert client.put("/api/v1/settings", json={"ai_mode": "Z"}).status_code == 400
    assert client.put("/api/v1/settings", json={"ai_mode": "B"}).json()["ai_mode"] == "B"


def test_local_cli_mode_executes_node(client, fakebin):
    payload = json.dumps(VALID_SOURCING)
    make_exec(fakebin / "gemini", "cat <<'EOF'\n```json\n" + payload + "\n```\nEOF\n")
    client.put("/api/v1/settings", json={"ai_mode": "local_cli", "local_cli_provider": "gemini"})
    seed = client.post("/api/v1/profiles/import-seed/baoyang", json={"overwrite": True}).json()
    r = client.post("/api/v1/ai-nodes/sourcing/execute", json={"profile_id": seed["profile"]["id"]})
    assert r.status_code == 200, r.text
    assert r.json()["ok"] is True


def test_local_cli_failure_degrades_without_500(client, fakebin):
    make_exec(fakebin / "gemini", "echo err >&2\nexit 1\n")
    client.put("/api/v1/settings", json={"ai_mode": "local_cli", "local_cli_provider": "gemini"})
    seed = client.post("/api/v1/profiles/import-seed/baoyang", json={"overwrite": True}).json()
    r = client.post("/api/v1/ai-nodes/sourcing/execute",
                    json={"profile_id": seed["profile"]["id"], "mode": "local_cli"})
    assert r.status_code == 400
    assert "本机 CLI" in json.dumps(r.json(), ensure_ascii=False)
