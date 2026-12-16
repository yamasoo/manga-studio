"""ComfyUI 對外請求不跟隨重新導向（避免允許的主機把請求轉到別的主機）。"""
from __future__ import annotations

import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
for extra in (ROOT, ROOT / "modules", ROOT / "vendor" / "fekit" / "py"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

from modules.t2c import comfy


def _serve(status, headers=(), body=b"{}"):
    hits = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path)
            self.send_response(status)
            for key, value in headers:
                self.send_header(key, value)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, hits


def test_redirect_is_not_followed():
    target, target_hits = _serve(200, body=b'{"ok": true}')
    source, source_hits = _serve(302, headers=[("Location", "http://127.0.0.1:%d/secret" % target.server_port)])
    try:
        with pytest.raises(comfy.ComfyError):
            comfy.object_info("http://127.0.0.1:%d" % source.server_port, timeout=3)
        assert target_hits == []
        assert source_hits
    finally:
        source.shutdown()
        target.shutdown()

