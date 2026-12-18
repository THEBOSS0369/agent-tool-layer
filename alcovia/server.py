"""Standard-library HTTP server: no third-party dependencies to install."""
from __future__ import annotations

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import app
from .data import Store

ROOT = Path(__file__).resolve().parent.parent


def make_store() -> Store:
    return Store(Path(os.environ.get("DATA_DIR", ROOT / "data")),
                 Path(os.environ.get("ACTIONS_LOG", ROOT / "actions_log.jsonl")))


def make_handler(store: Store):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):  # keep test output quiet
            pass

        def _send(self, status: int, body) -> None:
            payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def _path(self) -> str:
            return self.path.split("?", 1)[0].rstrip("/") or "/"

        def do_GET(self):
            path = self._path()
            if path == "/tools":
                self._send(200, app.list_tools())
            elif path == "/":
                self._send(200, app.ok({"service": "alcovia-tool-layer", "tools": "/tools"}))
            else:
                self._send(404, app.err("not_found", "Unknown path."))

        def do_POST(self):
            path = self._path()
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b""
            if path == "/reset":
                store.reset()
                self._send(200, app.ok({"reset": True}))
                return
            if path.startswith("/tools/"):
                try:
                    body = json.loads(raw.decode("utf-8") or "{}")
                except (ValueError, UnicodeDecodeError):
                    self._send(400, app.err("invalid_request", "Request body is not valid JSON."))
                    return
                status, payload = app.call_tool(store, path[len("/tools/"):], body)
                self._send(status, payload)
                return
            self._send(404, app.err("not_found", "Unknown path."))

    return Handler


class ToolHTTPServer(ThreadingHTTPServer):
    # Default TCPServer backlog is 5, which can reset concurrent bursts on macOS.
    request_queue_size = 64


def serve(host: str = "0.0.0.0", port: int | None = None) -> None:
    port = port or int(os.environ.get("PORT", "8000"))
    store = make_store()
    server = ToolHTTPServer((host, port), make_handler(store))
    print(f"Alcovia tool layer listening on http://{host}:{port}  (GET /tools, POST /tools/<name>, POST /reset)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
