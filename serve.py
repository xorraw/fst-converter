"""เปิดเว็บในเครื่องนี้เท่านั้น: python serve.py [port]  (ใช้ header ชุดเดียวกับตอนขึ้นเว็บจริง)"""
import functools, http.server, os, sys
from pathlib import Path
SITE = Path(__file__).resolve().parent / "site"
HEAD = [tuple(x.strip().split(": ", 1)) for x in (SITE / "_headers").read_text("utf-8").splitlines() if x.startswith("  ")]


class H(http.server.SimpleHTTPRequestHandler):
    extensions_map = {**http.server.SimpleHTTPRequestHandler.extensions_map, ".js": "text/javascript; charset=utf-8", ".py": "text/plain; charset=utf-8", ".html": "text/html; charset=utf-8", ".woff2": "font/woff2"}

    def end_headers(self):
        for k, v in HEAD: self.send_header(k, v)
        self.send_header("Cache-Control", "no-store"); super().end_headers()


port = int(os.environ.get("PORT") or (sys.argv[1] if len(sys.argv) > 1 else 8123))
print(f"http://localhost:{port}", flush=True)
http.server.ThreadingHTTPServer(("127.0.0.1", port), functools.partial(H, directory=str(SITE))).serve_forever()
