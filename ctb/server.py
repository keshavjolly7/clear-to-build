"""A small local web server. It listens on this computer only."""
from __future__ import annotations

import json
import os
import pathlib
import sys
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import assistant, yourdata
from .excel import MAX_FILE
from .service import ROOT, Service

PORT = int(os.environ.get("CTB_PORT", "8790"))
HOSTS = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
RESULTS = ROOT / "results" / "results.json"


def make_handler(service):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def send(self, body, code=200, kind="application/json"):
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", kind if kind == XLSX else kind + "; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def allowed(self):
            """Only this app's own page may use it, so another website open in the browser cannot."""
            origin = self.headers.get("Origin")
            return self.headers.get("Host") in HOSTS and (origin is None or origin.removeprefix("http://") in HOSTS)

        def do_GET(self):
            if not self.allowed():
                return self.send({"error": "Not allowed"}, 403)
            path = self.path.split("?")[0]
            if path == "/":
                return self.send((ROOT / "web" / "index.html").read_bytes(), kind="text/html")
            if path == "/api/state":
                return self.send({**service.state(), "assistant": assistant.provider()})
            if path == "/api/results":
                return self.send(json.loads(RESULTS.read_text()) if RESULTS.exists() else {})
            if path == "/sample-orders.xlsx":
                return self.send((ROOT / "docs" / "sample-orders.xlsx").read_bytes(), kind=XLSX)
            if path == "/sample-datacenter.xlsx":
                return self.send((ROOT / "docs" / "sample-datacenter.xlsx").read_bytes(), kind=XLSX)
            self.send({"error": "Not found"}, 404)

        def do_POST(self):
            try:
                size = int(self.headers.get("Content-Length", 0))
                book = self.path == "/api/your-data"
                if not 0 <= size <= (MAX_FILE if book else 100_000):
                    return self.send({"error": "Too large"}, 413)
                raw = self.rfile.read(size)
                if not self.allowed() or not self.headers.get("Content-Type", "").startswith(XLSX if book else "application/json"):
                    return self.send({"error": "Not allowed"}, 403)
                if book:
                    return self.send(yourdata.run(raw))
                b = json.loads(raw or b"{}")
                if self.path == "/api/decide":
                    service.decide(b["id"], bool(b["approve"]), b["title"])
                elif self.path == "/api/approve-all":
                    service.approve_all()
                elif self.path == "/api/next-day":
                    service.next_day()
                elif self.path == "/api/restart":
                    service.restart()
                elif self.path == "/api/ask":
                    return self.ask(b)
                else:
                    return self.send({"error": "Not found"}, 404)
                self.send({**service.state(), "assistant": assistant.provider()})
            except (ValueError, KeyError, TypeError, StopIteration) as e:
                self.send({"error": str(e) or "That request could not be read"}, 400)

        def ask(self, b):
            q = str(b.get("question", "")).strip()[:1000]
            if not q:
                return self.send({"error": "Type a question first"}, 400)
            history = [{"q": str(h["q"])[:1000], "a": str(h["a"])[:4000]} for h in b.get("history", [])]
            try:
                self.send(assistant.ask(service, q, history))
            except assistant.AssistantError as e:
                self.send({"error": str(e)}, 502)

    return Handler


def main():
    ThreadingHTTPServer.allow_reuse_address = False
    url = f"http://127.0.0.1:{PORT}"
    try:
        server = ThreadingHTTPServer(("127.0.0.1", PORT), make_handler(Service(os.environ.get("CTB_DB"))))
    except OSError:
        print(f"Clear to Build is already running at {url}")
        sys.exit(1)
    print(f"Clear to Build is running at {url}  (Ctrl+C to stop)")
    if "--open" in sys.argv:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
