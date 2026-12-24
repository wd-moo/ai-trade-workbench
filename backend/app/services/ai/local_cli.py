"""本机 AI CLI 自动发现与安全调用（gemini / codex / claude / agy / grok）。

安全约束：永不 shell=True；参数列表传参；独立空临时目录作 cwd；输出字节上限；严格超时。
"""

from __future__ import annotations

import glob
import os
import re
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

VERSION_TIMEOUT_SEC = 3
MAX_OUTPUT_BYTES = 512 * 1024
MIN_TIMEOUT_SEC = 10
MAX_TIMEOUT_SEC = 300
DEFAULT_TIMEOUT_SEC = 60

_SHELL_META = re.compile(r"[;&|`$<>(){}\[\]*?!\"'\\\n\r\t\x00~#]")


@dataclass(frozen=True)
class CliSpec:
    id: str
    name: str
    command: str
    # 非交互单次推理参数；{model} 段仅在设置了模型名时附加；提示词作为最后一个参数。
    prompt_args: tuple[str, ...]
    model_flag: tuple[str, ...] = ("--model",)
    notes: str = ""


# 适配器映射：新增/调整 CLI 参数只需改这里。
CLI_SPECS: dict[str, CliSpec] = {
    "gemini": CliSpec("gemini", "Gemini CLI", "gemini", ("-p",), notes="Google 账号登录订阅"),
    "codex": CliSpec("codex", "Codex CLI", "codex", ("exec",), notes="ChatGPT 订阅登录"),
    "claude": CliSpec("claude", "Claude Code CLI", "claude", ("-p",), notes="Claude 订阅登录"),
    "agy": CliSpec("agy", "Antigravity CLI", "agy", ("-p",), notes="Antigravity 订阅登录"),
    "grok": CliSpec("grok", "Grok CLI", "grok", ("-p",), notes="xAI 账号登录"),
}
CLI_IDS = tuple(CLI_SPECS)


class LocalCliError(RuntimeError):
    pass


def clamp_timeout(value: Any) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return DEFAULT_TIMEOUT_SEC
    return max(MIN_TIMEOUT_SEC, min(MAX_TIMEOUT_SEC, n))


def validate_custom_path(raw: Any) -> str:
    """必须为已存在的普通可执行文件绝对路径，拒绝 shell 元字符与相对路径。"""
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("路径不能为空")
    text = raw.strip()
    if _SHELL_META.search(text):
        raise ValueError("路径含有非法字符")
    if not os.path.isabs(text):
        raise ValueError("必须是绝对路径")
    if ".." in Path(text).parts:
        raise ValueError("路径不允许包含 ..")
    p = Path(text)
    if not p.is_file():
        raise ValueError("文件不存在或不是普通文件")
    if not os.access(text, os.X_OK):
        raise ValueError("文件不可执行")
    return text


def sanitize_custom_paths(mapping: Any) -> dict[str, str]:
    if mapping in (None, ""):
        return {}
    if not isinstance(mapping, dict):
        raise ValueError("local_cli_custom_paths 必须是对象")
    out: dict[str, str] = {}
    for key, value in mapping.items():
        if key not in CLI_SPECS:
            raise ValueError(f"不支持的 CLI：{key}")
        if value in (None, ""):
            continue
        try:
            out[key] = validate_custom_path(value)
        except ValueError as exc:
            raise ValueError(f"{key}：{exc}") from exc
    return out


def search_dirs() -> list[tuple[str, str]]:
    """返回 (目录, 来源) 列表，PATH 优先。"""
    home = Path.home()
    dirs: list[tuple[str, str]] = []
    for d in (os.environ.get("PATH") or "").split(os.pathsep):
        if d:
            dirs.append((d, "PATH"))
    common = [
        "/opt/homebrew/bin",
        "/usr/local/bin",
        str(home / ".local/bin"),
        str(home / ".npm-global/bin"),
        str(home / ".volta/bin"),
        str(home / "bin"),
    ]
    common += sorted(glob.glob(str(home / ".nvm/versions/node/*/bin")), reverse=True)
    for d in common:
        dirs.append((d, "common_dir"))
    seen: set[str] = set()
    result = []
    for d, src in dirs:
        if d not in seen:
            seen.add(d)
            result.append((d, src))
    return result


def _is_exec_file(path: str) -> bool:
    return os.path.isfile(path) and os.access(path, os.X_OK)


def locate(spec: CliSpec, custom_paths: dict[str, str] | None = None) -> tuple[str | None, str]:
    custom = (custom_paths or {}).get(spec.id)
    if custom:
        try:
            return validate_custom_path(custom), "custom"
        except ValueError:
            pass
    for directory, source in search_dirs():
        candidate = os.path.join(directory, spec.command)
        if _is_exec_file(candidate):
            return candidate, source
    found = shutil.which(spec.command)
    if found:
        return found, "PATH"
    return None, ""


def _run_env() -> dict[str, str]:
    env = dict(os.environ)
    extra = [d for d, _ in search_dirs()]
    env["PATH"] = os.pathsep.join(dict.fromkeys(extra + (env.get("PATH") or "").split(os.pathsep)))
    return env


def _probe_version(path: str) -> str:
    try:
        with tempfile.TemporaryDirectory(prefix="haiyu-cli-ver-") as cwd:
            proc = subprocess.run(
                [path, "--version"],
                shell=False,
                cwd=cwd,
                capture_output=True,
                timeout=VERSION_TIMEOUT_SEC,
                env=_run_env(),
                stdin=subprocess.DEVNULL,
            )
        text = (proc.stdout or proc.stderr or b"").decode("utf-8", "replace").strip()
        return text.splitlines()[0][:120] if text else ""
    except (subprocess.TimeoutExpired, OSError, ValueError):
        return ""


def discover_local_clis(custom_paths: dict[str, str] | None = None) -> list[dict[str, Any]]:
    items = []
    for spec in CLI_SPECS.values():
        path, source = locate(spec, custom_paths)
        items.append(
            {
                "id": spec.id,
                "name": spec.name,
                "command": spec.command,
                "found": bool(path),
                "path": path or "",
                "version": _probe_version(path) if path else "",
                "source": source,
                "notes": spec.notes if path else f"未检测到 {spec.command}，请先安装并登录",
            }
        )
    return items


def build_argv(spec: CliSpec, path: str, prompt: str, model: str | None = None) -> list[str]:
    argv = [path]
    model = (model or "").strip()
    if model:
        if not re.fullmatch(r"[A-Za-z0-9._:/\-]{1,100}", model):
            raise LocalCliError("模型名含有非法字符")
        argv += [*spec.model_flag, model]
    argv += [*spec.prompt_args, prompt]
    return argv


def run_cli(
    cli_id: str,
    prompt: str,
    *,
    model: str | None = None,
    timeout_sec: Any = DEFAULT_TIMEOUT_SEC,
    custom_paths: dict[str, str] | None = None,
) -> str:
    spec = CLI_SPECS.get(cli_id)
    if spec is None:
        raise LocalCliError(f"不支持的本机 CLI：{cli_id}")
    path, _ = locate(spec, custom_paths)
    if not path:
        raise LocalCliError(f"未找到本机 CLI：{spec.command}，请先安装并登录")
    timeout = clamp_timeout(timeout_sec)
    argv = build_argv(spec, path, prompt, model)
    out_buf = tempfile.SpooledTemporaryFile(max_size=MAX_OUTPUT_BYTES + 1)
    err_buf = tempfile.SpooledTemporaryFile(max_size=64 * 1024)
    try:
        with tempfile.TemporaryDirectory(prefix="haiyu-cli-run-") as cwd:
            try:
                proc = subprocess.Popen(
                    argv,
                    shell=False,
                    cwd=cwd,
                    stdin=subprocess.DEVNULL,
                    stdout=out_buf,
                    stderr=err_buf,
                    env=_run_env(),
                )
            except OSError as exc:
                raise LocalCliError(f"无法启动 {spec.command}：{exc.__class__.__name__}") from exc
            try:
                proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
                raise LocalCliError(f"{spec.command} 执行超时（{timeout}s）") from None
        out_buf.seek(0)
        out = out_buf.read(MAX_OUTPUT_BYTES).decode("utf-8", "replace")
        err_buf.seek(0)
        err = err_buf.read(2000).decode("utf-8", "replace").strip()
        if proc.returncode != 0:
            raise LocalCliError(
                f"{spec.command} 退出码 {proc.returncode}：{(err or out.strip())[:300] or '无输出'}"
            )
        if not out.strip():
            raise LocalCliError(f"{spec.command} 返回空输出")
        return out
    finally:
        out_buf.close()
        err_buf.close()


def probe_cli(
    cli_id: str,
    *,
    model: str | None = None,
    timeout_sec: Any = DEFAULT_TIMEOUT_SEC,
    custom_paths: dict[str, str] | None = None,
) -> dict[str, Any]:
    started = time.monotonic()
    try:
        out = run_cli(
            cli_id,
            "Reply OK",
            model=model,
            timeout_sec=timeout_sec,
            custom_paths=custom_paths,
        )
        return {
            "ok": True,
            "cli": cli_id,
            "elapsed_ms": int((time.monotonic() - started) * 1000),
            "output": out.strip()[:200],
            "error": "",
        }
    except LocalCliError as exc:
        return {
            "ok": False,
            "cli": cli_id,
            "elapsed_ms": int((time.monotonic() - started) * 1000),
            "output": "",
            "error": str(exc),
        }
