"""本机 AI CLI 自动发现与安全调用（gemini / codex / claude / grok）。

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
    "gemini": CliSpec("gemini", "Gemini CLI", "gemini", ("--approval-mode=default", "--sandbox"),
                      prompt_mode="eq", prompt_flag="--prompt", notes="Google 账号登录订阅"),
    "codex": CliSpec("codex", "Codex CLI", "codex",
                     ("exec", "--skip-git-repo-check", "-s", "read-only"), model_flag=("-m",),
                     prompt_mode="stdin", tail_args=("-",), notes="ChatGPT 订阅登录"),
    "claude": CliSpec("claude", "Claude Code CLI", "claude",
                      ("-p", "--tools", "", "--strict-mcp-config", "--no-session-persistence"),
                      prompt_mode="stdin", notes="Claude 订阅登录"),
    "grok": CliSpec("grok", "Grok CLI", "grok", ("--tools", ""),
                    prompt_mode="eq", prompt_flag="--single", notes="xAI 账号登录"),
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


def _extra_user_bin_dirs() -> list[str]:
    """包管理器/安装器的固定全局 bin 目录（不含 shims、不含任意 PATH 目录）。"""
    home = Path.home()
    return [
        str(home / ".bun/bin"),
        str(home / ".grok/bin"),
        str(home / ".yarn/bin"),
        str(home / ".local/share/pnpm"),
        str(home / "Library/pnpm"),
    ]


def _app_roots() -> list[str]:
    return [str(Path.home() / "Applications"), "/Applications"]


_CODEX_APPS = ("ChatGPT.app", "Codex.app")
_CODEX_APP_SUBDIRS = ("Contents/Resources/codex-cli/bin", "Contents/Resources")


def _codex_app_bin_dirs() -> list[str]:
    return [os.path.join(root, app, sub) for sub in _CODEX_APP_SUBDIRS for root in _app_roots() for app in _CODEX_APPS]


def _trusted_bin_dirs() -> list[str]:
    home = Path.home()
    dirs = [
        str(home / ".local/bin"), "/opt/homebrew/bin", "/usr/local/bin", str(home / ".npm-global/bin"),
        str(home / ".volta/bin"), str(home / "bin"),
    ]
    dirs += glob.glob(str(home / ".nvm/versions/node/*/bin"))
    dirs += _extra_user_bin_dirs() + _codex_app_bin_dirs()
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
    for d in (str(home / ".local/share/pnpm"), str(home / "Library/pnpm"), *_codex_app_bin_dirs()):
        exact_only.update({d, os.path.realpath(d)})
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


SHELL_HYDRATION_TIMEOUT_SEC = 5.0
SHELL_HYDRATION_TTL_SEC = 600.0
_SHELL_ALLOWED_DIRS = ("/bin", "/usr/bin", "/usr/local/bin", "/opt/homebrew/bin", "/run/current-system/sw/bin")
_SHELL_ALLOWED_NAMES = frozenset({"bash", "zsh", "fish", "sh", "dash", "ksh"})
_PATH_START = "__HAIYU_PATH_START__"
_PATH_END = "__HAIYU_PATH_END__"
_SHELL_CACHE: dict[str, Any] = {}


def reset_shell_cache() -> None:
    _SHELL_CACHE.clear()


def shell_hydration_skipped() -> bool:
    return bool(os.environ.get("HAIYU_SKIP_SHELL_HYDRATION", "").strip()) or local_cli_disabled()


def _allowed_shell() -> str | None:
    """仅接受系统/包管理器目录下的常见 shell，拒绝任意 $SHELL。"""
    raw = (os.environ.get("SHELL") or "").strip()
    if not raw or not os.path.isabs(raw) or _SHELL_META.search(raw) or ".." in Path(raw).parts:
        return None
    directory, name = os.path.split(os.path.normpath(raw))
    if name not in _SHELL_ALLOWED_NAMES or directory not in _SHELL_ALLOWED_DIRS:
        return None
    return raw if _is_exec_file(raw) else None


def parse_shell_path(output: str) -> list[str]:
    match = re.search(re.escape(_PATH_START) + r"(.*?)" + re.escape(_PATH_END), output or "", re.S)
    if not match:
        return []
    segments: list[str] = []
    for part in match.group(1).strip().split(os.pathsep):
        part = part.strip()
        if (
            part
            and os.path.isabs(part)
            and len(part) < 1024
            and not re.search(r"[\x00-\x1f]", part)
            and part not in segments
        ):
            segments.append(part)
    return segments[:100]


def hydrate_shell_path(timeout_sec: float | None = None, refresh: bool = False) -> dict[str, Any]:
    """用登录+交互 shell（-ilc + 哨兵）读取用户 PATH。失败安全降级为空列表；结果短期缓存。"""
    now = time.monotonic()
    cached = _SHELL_CACHE.get("value")
    if cached and not refresh and now - _SHELL_CACHE["at"] < SHELL_HYDRATION_TTL_SEC:
        return {**cached, "cached": True}
    result = _probe_shell_path(timeout_sec if timeout_sec is not None else SHELL_HYDRATION_TIMEOUT_SEC)
    _SHELL_CACHE.update(value=result, at=now)
    return {**result, "cached": False}


def _probe_shell_path(timeout: float) -> dict[str, Any]:
    base = {"ok": False, "segments": [], "shell": "", "reason": ""}
    if os.name == "nt":
        return {**base, "reason": "unsupported_platform"}
    if shell_hydration_skipped():
        return {**base, "reason": "skipped"}
    shell = _allowed_shell()
    if shell is None:
        return {**base, "reason": "shell_not_allowed"}
    env = {k: os.environ[k] for k in _ENV_KEEP if os.environ.get(k)}
    env["HAIYU_SHELL_PATH_PROBE"] = "1"
    env["TERM"] = "dumb"
    script = f"echo {_PATH_START}; printenv PATH; echo {_PATH_END}"
    try:
        proc = subprocess.Popen(
            [shell, "-ilc", script],
            shell=False,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=env,
            cwd=tempfile.gettempdir(),
            start_new_session=True,
        )
    except OSError:
        return {**base, "shell": shell, "reason": "spawn_failed"}
    try:
        out, _ = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            proc.kill()
        proc.communicate()
        return {**base, "shell": shell, "reason": "timeout"}
    segments = parse_shell_path(out[:65536].decode("utf-8", "replace"))
    if not segments:
        return {**base, "shell": shell, "reason": "no_path_in_output"}
    return {"ok": True, "segments": segments, "shell": shell, "reason": "none"}


def _fallback_dirs() -> list[str]:
    home = Path.home()
    dirs = [
        "/opt/homebrew/bin",
        "/usr/local/bin",
        str(home / ".local/bin"),
        str(home / ".npm-global/bin"),
        str(home / ".volta/bin"),
        str(home / ".asdf/shims"),
        str(home / ".local/share/mise/shims"),
        str(home / ".bun/bin"),
        str(home / ".grok/bin"),
        str(home / ".yarn/bin"),
        str(home / ".local/share/pnpm"),
        str(home / "Library/pnpm"),
        str(home / "bin"),
        "/home/linuxbrew/.linuxbrew/bin",
    ]
    for var, sub in (("PNPM_HOME", ""), ("BUN_INSTALL", "bin"), ("VOLTA_HOME", "bin"), ("NPM_CONFIG_PREFIX", "bin"), ("npm_config_prefix", "bin")):
        value = (os.environ.get(var) or "").strip()
        if value and os.path.isabs(value):
            dirs.append(os.path.join(value, sub) if sub else value)
    dirs += sorted(glob.glob(str(home / ".nvm/versions/node/*/bin")), reverse=True)
    dirs += sorted(glob.glob(str(home / ".fnm/node-versions/*/installation/bin")), reverse=True)
    dirs += sorted(glob.glob(str(home / ".local/share/fnm/node-versions/*/installation/bin")), reverse=True)
    dirs.append(str(home / ".local/share/fnm/aliases/default/bin"))
    return dirs


def search_dirs(hydrate: bool = True) -> list[tuple[str, str]]:
    """返回 (目录, 来源) 列表：PATH → 登录 shell PATH → 回退目录。仅用于发现，是否可执行由 realpath 可信检查决定。"""
    dirs: list[tuple[str, str]] = []
    for d in (os.environ.get("PATH") or "").split(os.pathsep):
        if d:
            dirs.append((d, "PATH"))
    if hydrate and not shell_hydration_skipped():
        for d in hydrate_shell_path()["segments"]:
            dirs.append((d, "shell_path"))
    for d in _fallback_dirs():
        dirs.append((d, "common_dir"))
    seen: set[str] = set()
    result = []
    for d, src in dirs:
        if d not in seen:
            seen.add(d)
            result.append((d, src))
    return result


def _discovery_roots() -> list[str]:
    home = Path.home()
    extra = [
        home / ".asdf", home / ".local/share/mise", home / ".fnm", home / ".local/share/fnm",
        home / ".nvm", home / ".volta", home / ".bun", home / ".grok", home / ".yarn",
        home / ".local/share/pnpm", home / "Library/pnpm", home / ".npm-global",
        Path("/opt/homebrew"), Path("/usr/local"), Path("/home/linuxbrew/.linuxbrew"),
    ]
    for root in _app_roots():
        extra += [Path(root) / app for app in _CODEX_APPS]
    roots = list(_trusted_roots())
    for item in extra:
        roots += [str(item), os.path.realpath(str(item))]
    return roots


def realpath_trusted(path: str) -> bool:
    """发现到的可执行文件，其 realpath 必须落在可信安装前缀内（/tmp、/usr/bin 等不可信）。"""
    try:
        real = os.path.realpath(path)
    except (OSError, ValueError):
        return False
    return any(_under(real, r) for r in _discovery_roots())


def _is_exec_file(path: str) -> bool:
    return os.path.isfile(path) and os.access(path, os.X_OK)


def codex_app_candidates() -> list[str]:
    return [os.path.join(d, "codex") for d in _codex_app_bin_dirs()]


def locate_detail(
    spec: CliSpec, custom_paths: dict[str, str] | None = None, hydrate: bool = True
) -> dict[str, Any]:
    custom = (custom_paths or {}).get(spec.id)
    if custom:
        try:
            return {"path": validate_custom_path(spec.id, custom), "source": "custom", "untrusted": ""}
        except ValueError:
            pass
    candidates = [(os.path.join(d, spec.command), src) for d, src in search_dirs(hydrate)]
    if spec.id == "codex":
        candidates += [(p, "codex_app") for p in codex_app_candidates()]
    untrusted = ""
    for candidate, source in candidates:
        if not _is_exec_file(candidate):
            continue
        if realpath_trusted(candidate):
            return {"path": candidate, "source": source, "untrusted": ""}
        untrusted = untrusted or candidate
    return {"path": None, "source": "", "untrusted": untrusted}


def locate(spec: CliSpec, custom_paths: dict[str, str] | None = None) -> tuple[str | None, str]:
    found = locate_detail(spec, custom_paths)
    return found["path"], found["source"]


_ENV_KEEP = ("HOME", "PATH", "USER", "LOGNAME", "LANG", "LC_ALL", "TMPDIR", "TERM",
             "XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME",
             "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "ALL_PROXY",
             "http_proxy", "https_proxy", "no_proxy", "all_proxy")


def _run_env() -> dict[str, str]:
    """严格白名单环境变量，绝不透传宿主机其它变量。"""
    env = {k: os.environ[k] for k in _ENV_KEEP if os.environ.get(k)}
    extra = [d for d, src in search_dirs() if src == "PATH" or realpath_trusted(d)]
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


_INSTALL_HINTS = {
    "gemini": "npm install -g @google/gemini-cli，然后运行 gemini 完成登录",
    "codex": "npm install -g @openai/codex，或安装 Codex / ChatGPT 桌面版，然后运行 codex login",
    "claude": "npm install -g @anthropic-ai/claude-code，然后运行 claude 完成登录",
    "grok": "按 xAI 官方文档安装 grok 命令行并登录（默认安装到 ~/.grok/bin）",
}
_ANTIGRAVITY_REASON = "agy 暂不作为执行后端：其非交互调用方式尚未经过只读/禁工具安全评审，仅做检测与提示"


def discover_local_clis(custom_paths: dict[str, str] | None = None, hydrate: bool = False) -> list[dict[str, Any]]:
    if local_cli_disabled():
        raise LocalCliError("发布环境已禁用本机 CLI 模式")
    items = []
    for spec in CLI_SPECS.values():
        found = locate_detail(spec, custom_paths, hydrate=hydrate)
        path = found["path"]
        if path:
            status, notes = "ready", spec.notes
        elif found["untrusted"]:
            status = "untrusted"
            notes = f"在 {found['untrusted']} 发现同名命令，但真实路径不在可信安装目录内，已忽略"
        else:
            status, notes = "missing", f"未检测到 {spec.command}，请先安装并登录"
        items.append(
            {
                "id": spec.id,
                "name": spec.name,
                "command": spec.command,
                "found": bool(path),
                "path": path or "",
                "version": _probe_version(path) if path else "",
                "source": found["source"],
                "notes": notes,
                "runnable": bool(path),
                "status": status,
                "install_hint": _INSTALL_HINTS.get(spec.id, ""),
                "desktop_app_found": False,
                "desktop_app_path": "",
            }
        )
    for item in items:
        if item["id"] == "codex" and item["source"] == "codex_app":
            item["desktop_app_found"] = True
            item["desktop_app_path"] = item["path"]
    return items


def antigravity_entry(hydrate: bool = False) -> dict[str, Any]:
    """Antigravity 仅检测不执行：永远 runnable=False，且不在 CLI_SPECS 内。"""
    desktop = next(
        (p for p in (os.path.join(r, "Antigravity.app") for r in _app_roots()) if os.path.isdir(p)), ""
    )
    cli_path, cli_source = "", ""
    for directory, source in search_dirs(hydrate):
        candidate = os.path.join(directory, "agy")
        if _is_exec_file(candidate):
            cli_path, cli_source = candidate, source
            break
    if desktop and not cli_path:
        status, notes = "desktop_only", f"已装桌面版但未装 agy 命令行。{_ANTIGRAVITY_REASON}"
    elif cli_path:
        status, notes = "not_runnable", f"已检测到 agy 命令行。{_ANTIGRAVITY_REASON}"
    else:
        status, notes = "missing", f"未检测到 Antigravity。{_ANTIGRAVITY_REASON}"
    return {
        "id": "agy",
        "name": "Antigravity (agy)",
        "command": "agy",
        "found": bool(cli_path),
        "path": cli_path,
        "version": "",
        "source": cli_source,
        "notes": notes,
        "runnable": False,
        "status": status,
        "install_hint": "安装 agy 命令行后仍不会被用作执行后端" if not cli_path else "",
        "desktop_app_found": bool(desktop),
        "desktop_app_path": desktop,
    }


def scan_local_clis(custom_paths: dict[str, str] | None = None, hydrate: bool = True, refresh: bool = False) -> dict[str, Any]:
    if local_cli_disabled():
        raise LocalCliError("发布环境已禁用本机 CLI 模式")
    if refresh:
        reset_shell_cache()
    shell = hydrate_shell_path() if hydrate else {"ok": False, "segments": [], "shell": "", "reason": "skipped"}
    items = discover_local_clis(custom_paths, hydrate=hydrate)
    dirs = [{"dir": d, "source": src} for d, src in search_dirs(hydrate) if os.path.isdir(d)]
    return {
        "items": items,
        "non_runnable": [antigravity_entry(hydrate)],
        "shell_hydration": {k: shell.get(k) for k in ("ok", "shell", "reason", "cached")} | {"segments": len(shell["segments"])},
        "scanned_dirs": dirs,
    }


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
