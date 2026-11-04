"""A tiny static server for the demo "customer" site: only envs/ and sdk/, nothing else.

Used by `make demo-redteam` and the tests. Everything is local, so the demo runs offline.
"""
from __future__ import annotations

import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

from server.config import ROOT

SERVED = ("/envs/", "/sdk/")


class Handler(SimpleHTTPRequestHandler):
    def do_GET(self):  # noqa: N802 (http.server naming)
        if not self.path.split("?")[0].startswith(SERVED):
            self.send_error(404)
            return
        super().do_GET()

    def do_POST(self):  # noqa: N802
        self.send_error(404)

    def log_message(self, *args):  # keep test and demo output quiet
        pass


def start(port: int = 8765, host: str = "127.0.0.1") -> ThreadingHTTPServer:
    httpd = ThreadingHTTPServer((host, port), partial(Handler, directory=str(ROOT)))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd
