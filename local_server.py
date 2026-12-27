"""Test helper: serve public/ and call the Lambda handler with API Gateway events.

This is NOT how the app is run. The app runs with `sam local start-api`.
"""
import sys
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import app  # noqa: E402


class Handler(SimpleHTTPRequestHandler):
    def _api(self):
        parts = urlsplit(self.path)
        response = app.lambda_handler(
            {
                "httpMethod": self.command,
                "path": parts.path,
                "queryStringParameters": dict(parse_qsl(parts.query)) or None,
            },
            None,
        )
        body = response["body"].encode("utf-8")
        self.send_response(response["statusCode"])
        for name, value in response["headers"].items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self._api() if self.path.startswith("/api/") else super().do_GET()

    do_POST = _api

    def log_message(self, *args):
        pass


def start(port=0):
    server = ThreadingHTTPServer(
        ("127.0.0.1", port), partial(Handler, directory=str(ROOT / "public"))
    )
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_port}"
