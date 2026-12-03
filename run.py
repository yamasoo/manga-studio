#!/usr/bin/env python3
"""Comic Studio 本機啟動器：自動挑選空閒埠、僅綁 127.0.0.1、自動開啟瀏覽器。"""
from __future__ import annotations

import argparse
import socket
import sys
import threading
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "vendor" / "fekit" / "py") not in sys.path:
    sys.path.insert(0, str(ROOT / "vendor" / "fekit" / "py"))


def free_port(start: int = 8010, strict: bool = False) -> int:
    """找空閒埠。strict=True 時只試 start 本身，被占用就結束（給 t2x-suite 這種固定網址的啟動器用）。"""
    if strict:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                probe.bind(("127.0.0.1", start))
            except OSError:
                raise SystemExit("埠 %d 已被占用（--strict-port 不會自動換埠）。" % start)
        return start
    for port in range(start, start + 30):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                probe.bind(("127.0.0.1", port))
            except OSError:
                continue
            return port
    raise SystemExit("%d–%d 都被占用了，請關閉其中一個服務後再試。" % (start, start + 29))


def main(argv=None):
    parser = argparse.ArgumentParser(description="Comic Studio 漫畫工作台")
    parser.add_argument("--port", type=int, default=8010, help="起始埠（預設 8010）")
    parser.add_argument("--no-open", action="store_true", help="不自動開啟瀏覽器")
    parser.add_argument("--verbose", action="store_true", help="顯示每個 HTTP 請求")
    parser.add_argument("--strict-port", action="store_true", help="埠被占用時直接結束，不自動換到下一個埠")
    args = parser.parse_args(argv)

    import uvicorn
    from app import app

    port = free_port(args.port, strict=args.strict_port)
    url = "http://127.0.0.1:%d/" % port
    print("Comic Studio 啟動中：%s" % url)
    if not args.no_open:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    try:
        uvicorn.run(
            app,
            host="127.0.0.1",
            port=port,
            timeout_graceful_shutdown=2,
            access_log=args.verbose,
            log_level="info" if args.verbose else "warning",
        )
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
