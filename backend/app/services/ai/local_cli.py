"""本机 AI CLI 自动发现与安全调用（gemini / codex / claude / agy / grok）。

安全约束：永不 shell=True；参数列表传参；独立空临时目录作 cwd；输出字节上限；严格超时。
"""

from __future__ import annotations

import glob
import os
import re
import shutil
import signal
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
    # 只读/无工具的安全参数（位于模型参数之前）
    base_args: tuple[str, ...] = ()
    model_flag: tuple[str, ...] = ("--model",)
    # stdin：提示词走标准输入；eq：以 --flag=<prompt> 单参数形式传入（不会被当作独立选项解析）
    prompt_mode: str = "stdin"
    prompt_flag: str = ""
    tail_args: tuple[str, ...] = ()
    notes: str = ""


# 适配器映射：新增/调整 CLI 参数只需改这里。
CLI_SPECS: dict[str, CliSpec] = {
    "gemini": CliSpec("gemini", "Gemini CLI", "gemini", ("--approval-mode=default",),
                      prompt_mode="eq", prompt_flag="--prompt", notes="Google 账号登录订阅"),
    "codex": CliSpec("codex", "Codex CLI", "codex",
                     ("exec", "--skip-git-repo-check", "-s", "read-only"), model_flag=("-m",),
                     prompt_mode="stdin", tail_args=("-",), notes="ChatGPT 订阅登录"),
    "claude": CliSpec("claude", "Claude Code CLI", "claude",
                      ("-p", "--tools", "", "--no-session-persistence"),
                      prompt_mode="stdin", notes="Claude 订阅登录"),
    "agy": CliSpec("agy", "Antigravity CLI", "agy", ("--mode", "plan", "--sandbox"),
                   prompt_mode="eq", prompt_flag="--print", notes="Antigravity 订阅登录"),
    "grok": CliSpec("grok", "Grok CLI", "grok", (),
                    prompt_mode="eq", prompt_flag="--prompt", notes="xAI 账号登录"),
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


_INVALID_PATH_MSG = "自定义 CLI 路径无效或不在允许目录内"
_GENERIC_INTERPRETERS = re.compile(
    r"^(sh|bash|zsh|dash|ash|ksh|csh|tcsh|fish|env|node|nodejs|perl\d*|ruby\d*|php\d*|lua\d*|"
    r"python[\d.]*|pypy[\d.]*|busybox|sudo|su|osascript|pwsh|powershell)$",
    re.IGNORECASE,
)
_FORBIDDEN_ROOTS = ("/bin", "/usr/bin", "/sbin", "/usr/sbin", "/tmp", "/var/tmp", "/private/tmp", "/dev/shm")


def local_cli_disabled() -> bool:
    """发布环境（CURSOR_APP_ID / VERCEL）禁用 local_cli。"""
    return bool(os.environ.get("CURSOR_APP_ID", "").strip() or os.environ.get("VERCEL", "").strip())


def _under(path: str, root: str) -> bool:
    return path == root or path.startswith(root.rstrip("/") + "/")


def _injected_test_dirs() -> list[str]:
    if local_cli_disabled():
        return []
    out: list[str] = []
    for d in (os.environ.get("HAIYU_TEST_CLI_TRUSTED_DIRS") or "").split(os.pathsep):
        d = d.strip()
        if d and os.path.isabs(d):
            out += [d, os.path.realpath(d)]
    return out


def _trusted_bin_dirs() -> list[str]:
    home = Path.home()
    dirs = [
        str(home / ".local/bin"), "/opt/homebrew/bin", "/usr/local/bin", str(home / ".npm-global/bin"),
        str(home / ".volta/bin"), str(home / "bin"),
    ]
    dirs += glob.glob(str(home / ".nvm/versions/node/*/bin"))
    if not local_cli_disabled():
        for d in (os.environ.get("HAIYU_TEST_CLI_TRUSTED_DIRS") or "").split(os.pathsep):
            if d.strip() and os.path.isabs(d.strip()):
                dirs.append(d.strip())
    return [os.path.realpath(d) for d in dirs] + dirs


def _trusted_roots() -> list[str]:
    """realpath 允许落点：可信 bin 目录及其安装前缀（npm 包 lib 目录）。~/bin 与测试目录仅限本目录。"""
    home = Path.home()
    roots = list(_trusted_bin_dirs())
    exact_only = {str(home / "bin"), os.path.realpath(str(home / "bin"))}
    test_dirs = set()
    if not local_cli_disabled():
        for d in (os.environ.get("HAIYU_TEST_CLI_TRUSTED_DIRS") or "").split(os.pathsep):
            if d.strip():
                test_dirs.add(d.strip())
                test_dirs.add(os.path.realpath(d.strip()))
    for d in list(roots):
        if d in exact_only or d in test_dirs:
            continue
        parent = os.path.dirname(d)
        if parent not in ("/", "/usr", str(home)):
            roots.append(parent)
    return roots


def validate_custom_path(cli_id: str, raw_path: Any) -> str:
    """校验自定义 CLI 路径；任何失败统一抛 ValueError(固定文案)，不泄露存在性/权限差异。"""
    try:
        if cli_id not in CLI_SPECS or not isinstance(raw_path, str) or not raw_path.strip():
            raise ValueError(_INVALID_PATH_MSG)
        text = raw_path.strip()
        if _SHELL_META.search(text) or not os.path.isabs(text) or ".." in Path(text).parts:
            raise ValueError(_INVALID_PATH_MSG)
        orig = os.path.normpath(text)
        real = os.path.realpath(text)
        orig_dir, orig_name = os.path.split(orig)
        real_dir, real_name = os.path.split(real)
        if orig_name != cli_id:
            raise ValueError(_INVALID_PATH_MSG)
        for p in (orig, real):
            if any(_under(p, r) for r in _FORBIDDEN_ROOTS) and not any(
                _under(p, t) for t in _injected_test_dirs()
            ):
                raise ValueError(_INVALID_PATH_MSG)
        if _GENERIC_INTERPRETERS.match(orig_name) or _GENERIC_INTERPRETERS.match(real_name):
            raise ValueError(_INVALID_PATH_MSG)
        bins = _trusted_bin_dirs()
        if orig_dir not in bins:
            raise ValueError(_INVALID_PATH_MSG)
        if not any(_under(real, r) for r in _trusted_roots()):
            raise ValueError(_INVALID_PATH_MSG)
        if not (os.path.isfile(real) and os.access(real, os.X_OK)):
            raise ValueError(_INVALID_PATH_MSG)
        return orig
    except ValueError:
        raise
    except (OSError, RuntimeError, UnicodeError):
        raise ValueError(_INVALID_PATH_MSG) from None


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
            out[key] = validate_custom_path(key, value)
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
            return validate_custom_path(spec.id, custom), "custom"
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


_ENV_KEEP = ("HOME", "PATH", "USER", "LOGNAME", "LANG", "LC_ALL", "TMPDIR", "TERM",
             "XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME",
             "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "ALL_PROXY",
             "http_proxy", "https_proxy", "no_proxy", "all_proxy")


def _run_env() -> dict[str, str]:
    """严格白名单环境变量，绝不透传宿主机其它变量。"""
    env = {k: os.environ[k] for k in _ENV_KEEP if os.environ.get(k)}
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
    if local_cli_disabled():
        raise LocalCliError("发布环境已禁用本机 CLI 模式")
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


_MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/\-]{0,99}$")


def check_model(model: str | None) -> str:
    model = (model or "").strip()
    if model and not _MODEL_RE.fullmatch(model):
        raise LocalCliError("模型名含有非法字符")
    return model


def build_argv(spec: CliSpec, path: str, prompt: str, model: str | None = None) -> list[str]:
    """返回 argv；stdin 模式提示词不入 argv，eq 模式以 --flag=<prompt> 单参数传入。"""
    argv = [path, *spec.base_args]
    model = check_model(model)
    if model:
        argv += [*spec.model_flag, model]
    if spec.prompt_mode == "eq":
        argv.append(f"{spec.prompt_flag}={prompt}")
    argv += spec.tail_args
    return argv


def run_cli(
    cli_id: str,
    prompt: str,
    *,
    model: str | None = None,
    timeout_sec: Any = DEFAULT_TIMEOUT_SEC,
    custom_paths: dict[str, str] | None = None,
) -> str:
    if local_cli_disabled():
        raise LocalCliError("发布环境已禁用本机 CLI 模式")
    spec = CLI_SPECS.get(cli_id)
    if spec is None:
        raise LocalCliError(f"不支持的本机 CLI：{cli_id}")
    path, _ = locate(spec, custom_paths)
    if not path:
        raise LocalCliError(f"未找到本机 CLI：{spec.command}，请先安装并登录")
    timeout = clamp_timeout(timeout_sec)
    argv = build_argv(spec, path, prompt, model)
    in_buf = None
    if spec.prompt_mode == "stdin":
        in_buf = tempfile.SpooledTemporaryFile(max_size=1024 * 1024)
        in_buf.write(prompt.encode("utf-8"))
        in_buf.seek(0)
    out_buf = tempfile.SpooledTemporaryFile(max_size=MAX_OUTPUT_BYTES + 1)
    err_buf = tempfile.SpooledTemporaryFile(max_size=64 * 1024)
    try:
        with tempfile.TemporaryDirectory(prefix="haiyu-cli-run-") as cwd:
            try:
                proc = subprocess.Popen(
                    argv,
                    shell=False,
                    cwd=cwd,
                    stdin=in_buf if in_buf is not None else subprocess.DEVNULL,
                    stdout=out_buf,
                    stderr=err_buf,
                    env=_run_env(),
                    start_new_session=True,
                )
            except OSError as exc:
                raise LocalCliError(f"无法启动 {spec.command}：{exc.__class__.__name__}") from exc
            try:
                proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                except OSError:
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
        if in_buf is not None:
            in_buf.close()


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
