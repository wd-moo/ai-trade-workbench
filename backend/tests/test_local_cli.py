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
    monkeypatch.setenv("HAIYU_TEST_CLI_TRUSTED_DIRS", str(d))
    monkeypatch.delenv("CURSOR_APP_ID", raising=False)
    monkeypatch.delenv("VERCEL", raising=False)
    return d


def test_discover_four_clis(fakebin):
    items = lc.discover_local_clis()
    assert [i["id"] for i in items] == ["gemini", "codex", "claude", "grok"]
    assert "agy" not in lc.CLI_SPECS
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


def test_custom_path_validation(fakebin, tmp_path):
    good = fakebin / "gemini"
    assert lc.validate_custom_path("gemini", str(good)) == str(good)
    plain = fakebin / "claude"
    plain.chmod(0o644)
    outside = make_exec(tmp_path / "gemini", "echo hi\n")
    bad = ["", "gemini", "./gemini", f"{good}; rm -rf /", f"{good} && ls", "$(whoami)", f"{good}|cat",
           str(fakebin / "nope"), str(plain), str(fakebin), f"{fakebin}/../bin/gemini", str(outside),
           str(fakebin / "codex")]  # 文件名与 cli_id 不符
    for b in bad:
        with pytest.raises(ValueError, match="自定义 CLI 路径无效或不在允许目录内"):
            lc.validate_custom_path("gemini", b)
    with pytest.raises(ValueError):
        lc.sanitize_custom_paths({"evil": str(good)})


def test_custom_path_blocks_system_dirs_and_symlinks(fakebin, tmp_path):
    for target in ("/bin/sh", "/usr/bin/python3", "/tmp/evil", "/var/tmp/gemini", "/usr/bin/gemini", "/bin/gemini"):
        with pytest.raises(ValueError) as e:
            lc.validate_custom_path("gemini", target)
        assert str(e.value) == "自定义 CLI 路径无效或不在允许目录内"
    link = fakebin / "grok"
    link.unlink()
    link.symlink_to("/bin/sh")
    with pytest.raises(ValueError, match="无效"):
        lc.validate_custom_path("grok", str(link))
    # 指向可信前缀内 js 入口的 npm 风格符号链接允许
    lib = fakebin.parent / "lib" / "gemini.js"
    lib.parent.mkdir()
    make_exec(lib, "echo 1\n")
    ok = fakebin / "gemini"
    ok.unlink()
    ok.symlink_to(lib)
    with pytest.raises(ValueError):  # lib 不在受信任根内（仅 bin 目录本身）
        lc.validate_custom_path("gemini", str(ok))


def test_custom_path_no_permission_no_500(fakebin, monkeypatch):
    def boom(_p):
        raise PermissionError("denied")
    monkeypatch.setattr(lc.os.path, "realpath", boom)
    with pytest.raises(ValueError) as e:
        lc.validate_custom_path("gemini", str(fakebin / "gemini"))
    assert str(e.value) == "自定义 CLI 路径无效或不在允许目录内"


def test_custom_path_overrides_discovery(fakebin):
    items = {i["id"]: i for i in lc.discover_local_clis({"gemini": str(fakebin / "gemini")})}
    assert items["gemini"]["source"] == "custom"


def test_run_cli_args_cwd_and_adapters(fakebin, tmp_path):
    log = tmp_path / "argv.log"
    for cid in lc.CLI_IDS:
        make_exec(fakebin / cid, f'pwd > "{log}"\nprintf "%s\\n" "$@" >> "{log}"\ncat > "{log}.stdin"\necho OUT\n')
        out = lc.run_cli(cid, "hello world", model="m-1")
        assert out.strip() == "OUT"
        lines = log.read_text().splitlines()
        assert "haiyu-cli-run-" in lines[0] and not os.path.exists(lines[0])
        args = lines[1:]
        spec = lc.CLI_SPECS[cid]
        assert "--dangerously-skip-permissions" not in args
        assert [*spec.model_flag, "m-1"] == args[len(spec.base_args):len(spec.base_args) + len(spec.model_flag) + 1]
        if spec.prompt_mode == "stdin":
            assert "hello world" not in args
            assert Path(f"{log}.stdin").read_text() == "hello world"
        else:
            assert f"{spec.prompt_flag}=hello world" in args


def test_codex_args(fakebin, tmp_path):
    log = tmp_path / "codex.log"
    make_exec(fakebin / "codex", f'printf "%s\\n" "$@" > "{log}"\ncat > "{log}.stdin"\necho OUT\n')
    lc.run_cli("codex", "do it")
    args = log.read_text().splitlines()
    assert args == ["exec", "--skip-git-repo-check", "-s", "read-only", "-"]
    assert Path(f"{log}.stdin").read_text() == "do it"


def test_prompt_and_model_injection(fakebin, tmp_path):
    log = tmp_path / "a.log"
    make_exec(fakebin / "grok", f'printf "%s\\n" "$@" > "{log}"\necho OUT\n')
    lc.run_cli("grok", "--help")
    lines = log.read_text().splitlines()
    assert "--single=--help" in lines and "--help" not in lines
    assert lines[lines.index("--tools") + 1] == ""
    make_exec(fakebin / "gemini", f'printf "%s\\n" "$@" > "{log}"\necho OUT\n')
    lc.run_cli("gemini", "x")
    assert "--sandbox" in log.read_text().splitlines()
    make_exec(fakebin / "claude", f'printf "%s\\n" "$@" > "{log}"\ncat >/dev/null\necho OUT\n')
    lc.run_cli("claude", "x")
    assert "--strict-mcp-config" in log.read_text().splitlines()
    make_exec(fakebin / "claude", f'printf "%s\\n" "$@" > "{log}"\ncat > "{log}.in"\necho OUT\n')
    lc.run_cli("claude", "--help")
    assert "--help" not in log.read_text().splitlines()
    assert Path(f"{log}.in").read_text() == "--help"
    for cid in lc.CLI_IDS:
        for m in ("-x", "--help", "a b", "x;y"):
            with pytest.raises(lc.LocalCliError):
                lc.run_cli(cid, "x", model=m)


def test_env_whitelist(fakebin, tmp_path, monkeypatch):
    monkeypatch.setenv("SECRET_BINANCE_KEY", "topsecret")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-x")
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:1")
    log = tmp_path / "env.log"
    make_exec(fakebin / "gemini", f'env > "{log}"\necho OUT\n')
    lc.run_cli("gemini", "x")
    text = log.read_text()
    assert "topsecret" not in text and "SECRET_BINANCE_KEY" not in text and "OPENAI_API_KEY" not in text
    assert "HTTPS_PROXY=http://127.0.0.1:1" in text and "HOME=" in text


def test_published_env_disables_local_cli(client, fakebin, monkeypatch):
    monkeypatch.setenv("CURSOR_APP_ID", "app_test")
    monkeypatch.setattr("app.identity._verify_token", lambda t: {"sub": "u"})
    h = {"x-cursor-identity-v2": "t"}
    assert client.put("/api/v1/settings", json={"ai_mode": "local_cli"}, headers=h).status_code == 400
    assert client.get("/api/v1/settings/local-clis", headers=h).status_code == 400
    assert client.post("/api/v1/settings/local-clis/test", json={"cli": "gemini"}, headers=h).status_code == 400
    with pytest.raises(lc.LocalCliError):
        lc.run_cli("gemini", "x")
    from app.services.ai.providers import build_provider
    with pytest.raises(RuntimeError):
        build_provider("local_cli")


def test_timeout_kills_process_group(fakebin, tmp_path, monkeypatch):
    monkeypatch.setattr(lc, "MIN_TIMEOUT_SEC", 1)
    pidf = tmp_path / "child.pid"
    make_exec(fakebin / "grok", f'sleep 60 &\necho $! > "{pidf}"\nwait\n')
    with pytest.raises(lc.LocalCliError, match="超时"):
        lc.run_cli("grok", "x", timeout_sec=1)
    pid = int(pidf.read_text())
    import time
    for _ in range(30):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            break
        time.sleep(0.1)
    else:
        pytest.fail("后代进程未被清理")


def test_run_cli_timeout_nonzero_and_errors(fakebin):
    make_exec(fakebin / "codex", "echo boom >&2\nexit 3\n")
    with pytest.raises(lc.LocalCliError, match="退出码 3"):
        lc.run_cli("codex", "x")
    make_exec(fakebin / "claude", "exit 0\n")
    with pytest.raises(lc.LocalCliError, match="空输出"):
        lc.run_cli("claude", "x")
    with pytest.raises(lc.LocalCliError):
        lc.run_cli("grok", "x", model="bad model; rm")
    with pytest.raises(lc.LocalCliError):
        lc.run_cli("nonexistent", "x")


def test_timeout_clamp_and_output_cap(fakebin, monkeypatch):
    assert lc.clamp_timeout(1) == 10 and lc.clamp_timeout(9999) == 300
    assert lc.clamp_timeout("abc") == 60
    monkeypatch.setattr(lc, "MAX_OUTPUT_BYTES", 100)
    make_exec(fakebin / "grok", 'yes aaaaaaaaaa | head -c 5000\n')
    assert len(lc.run_cli("grok", "x").encode()) <= 100



def test_api_scan_and_probe(client, fakebin):
    r = client.get("/api/v1/settings/local-clis")
    assert r.status_code == 200
    items = r.json()["items"]
    assert len(items) == 4
    assert set(items[0]) >= {"id", "name", "command", "found", "path", "version", "source", "notes"}
    ok = client.post("/api/v1/settings/local-clis/test", json={"cli": "gemini"}).json()
    assert ok["ok"] is True and "OK" in ok["output"] and ok["elapsed_ms"] >= 0
    make_exec(fakebin / "codex", "exit 2\n")
    bad = client.post("/api/v1/settings/local-clis/test", json={"cli": "codex"})
    assert bad.status_code == 200 and bad.json()["ok"] is False and bad.json()["error"]
    assert client.post("/api/v1/settings/local-clis/test", json={"cli": "rm"}).status_code == 400
    assert client.post("/api/v1/settings/local-clis/test", json={"cli": "agy"}).status_code == 400


def test_settings_persist_and_validate(client, fakebin, tmp_path):
    mine = fakebin / "claude"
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


def test_pipeline_llm_mode_a_unavailable_and_mode_c_uses_local_cli(client, fakebin, monkeypatch):
    from app.services.pipeline import llm as pipeline_llm

    client.put("/api/v1/settings", json={"ai_mode": "A"})
    assert pipeline_llm.llm_available() is False

    monkeypatch.setattr(
        "app.services.ai.local_cli.discover_local_clis",
        lambda custom_paths=None, hydrate=False: [
            {"id": "gemini", "found": True, "runnable": True, "path": str(fakebin / "gemini")}
        ],
    )
    client.put("/api/v1/settings", json={"ai_mode": "C", "local_cli_provider": "gemini"})
    assert pipeline_llm.llm_available() is True

    called = {"provider": None, "http": False, "completed": False}

    class FakeProvider:
        def complete(self, prompt: str) -> str:
            called["completed"] = True
            return '{"ok": true}'

    def fake_build(mode=None):
        called["provider"] = "build"
        return FakeProvider()

    monkeypatch.setattr(pipeline_llm, "build_provider", fake_build)
    monkeypatch.setattr(
        "app.services.ai.providers.OpenAICompatProvider.complete",
        lambda self, prompt: called.__setitem__("http", True) or '{"ok": false}',
    )
    parsed = pipeline_llm.complete_json("return json")
    assert parsed == {"ok": True}
    assert called["provider"] == "build"
    assert called["completed"] is True
    assert called["http"] is False
