"""啟動 manga-studio（本機全離線漫畫翻譯與嵌字工作台）：python run.py [--port 8010] [--no-open]"""
import argparse
import socket
import threading
import webbrowser

import uvicorn

from app import app


def free_port(start):
    for port in range(start, start + 20):
        with socket.socket() as sock:
            try:
                sock.bind(("127.0.0.1", port))
            except OSError:
                continue
            return port
    raise SystemExit("找不到可用的埠（試了 %d–%d）" % (start, start + 19))


def main():
    ap = argparse.ArgumentParser(description="manga-studio：本機全離線漫畫翻譯與嵌字工作台")
    ap.add_argument("--port", type=int, default=8010)
    ap.add_argument("--no-open", action="store_true", help="不自動開瀏覽器")
    ap.add_argument("--verbose", action="store_true", help="顯示每筆 HTTP 請求紀錄")
    args = ap.parse_args()
    port = free_port(args.port)
    url = "http://127.0.0.1:%d/" % port
    print("manga-studio：%s（Ctrl+C 結束）" % url)
    if not args.no_open:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    uvicorn.run(
        app,
        host="127.0.0.1",
        port=port,
        timeout_graceful_shutdown=2,
        access_log=bool(args.verbose),
        log_level="info" if args.verbose else "warning",
    )


if __name__ == "__main__":
    main()
