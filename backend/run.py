"""本地启动入口：只监听 127.0.0.1，默认 8765，占用则自动换端口。"""

from __future__ import annotations

import json
import os
import socket
import sys
import threading
import time
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = Path(__file__).resolve().parent
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.config import DEFAULT_HOST, DEFAULT_PORT, PORT_SCAN_LIMIT, data_dir, runtime_path  # noqa: E402
from app.logging_setup import setup_logging  # noqa: E402


def find_free_port(host: str, start: int, limit: int) -> int:
    for port in range(start, start + limit):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind((host, port))
            except OSError:
                continue
            return port
    raise RuntimeError(f"在 {start}-{start + limit - 1} 范围内找不到可用端口")


def write_runtime(host: str, port: int) -> None:
    data_dir()
    runtime_path().write_text(
        json.dumps(
            {"host": host, "port": port, "url": f"http://{host}:{port}"},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )


def open_browser_later(url: str) -> None:
    def _open() -> None:
        time.sleep(1.2)
        try:
            webbrowser.open(url)
        except Exception:
            pass

    threading.Thread(target=_open, daemon=True).start()


def main() -> None:
    setup_logging()
    host = os.environ.get("WORKBENCH_HOST", DEFAULT_HOST)
    if host not in {"127.0.0.1", "localhost"}:
        host = DEFAULT_HOST
    preferred = int(os.environ.get("WORKBENCH_PORT", DEFAULT_PORT))
    port = find_free_port(host, preferred, PORT_SCAN_LIMIT)
    write_runtime(host, port)
    url = f"http://{host}:{port}"
    print("=" * 60)
    print("中小外贸企业 AI 获客工作台（本地 MVP / M1）")
    print(f"请在浏览器打开：{url}")
    print("数据目录：", data_dir())
    print("本服务只监听本机地址，不会对公网开放。")
    print("=" * 60)
    if os.environ.get("WORKBENCH_NO_BROWSER") != "1":
        open_browser_later(url)

    import uvicorn

    uvicorn.run(
        "app.main:app",
        host=host,
        port=port,
        reload=False,
        log_level="info",
    )


if __name__ == "__main__":
    main()
