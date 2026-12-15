"""Local server for the UWUr UI: static pages + JSON APIs (POST /api/matchup, /api/options,
/api/matrix, /api/allocate, /api/newrecruit; see uwur/webapi.py).

Usage: python tools/serve_ui.py [--port 8765] [--no-browser]
Then http://127.0.0.1:8765/  (mathhammer)  or  /index.html  (datasheet browser)

Listens on 127.0.0.1 only. The database bundle is built at start-up: restart after changing
UWUr_db.
"""
import argparse
import json
import sys
import threading
import traceback
from collections import OrderedDict
import webbrowser
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from build_ui import bundle_text  # noqa: E402
from uwur.db import Database, default_root  # noqa: E402
from uwur.webapi import ApiError, allocate, compute, engine, load_lists, matrix, options  # noqa: E402

UI = ROOT / "ui"
CACHED = {"/api/matchup", "/api/options", "/api/matrix", "/api/allocate"}  # pure functions of the payload
CACHE_SIZE = 256


def preload(db: Database) -> None:
    """Load every faction in the background, so the first requests don't pay for it."""
    e = engine(db)
    for f in e.factions():
        for v in f["views"]:
            try:
                e.faction(v["view"])
            except Exception:  # a broken view shows up when it is requested
                pass


class Handler(SimpleHTTPRequestHandler):
    db: Database = None
    data_js: bytes = b""
    # results of the computing APIs by (path, payload): the page asks again for the same matchup on
    # every re-render; the database is read once at start-up, so results never go stale
    results: "OrderedDict[str, bytes]" = OrderedDict()
    lock = threading.Lock()

    def log_message(self, fmt, *args):  # keep the console quiet except for errors
        if args and str(args[1]).startswith(("4", "5")):
            super().log_message(fmt, *args)

    def _send(self, status: int, body: bytes, ctype: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def end_headers(self):
        # Static files too (pages, common.js): a cached old script with a new page breaks the UI.
        if not any(h.startswith(b"Cache-Control") for h in getattr(self, "_headers_buffer", [])):
            self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path in ("/", ""):
            self.send_response(302)
            self.send_header("Location", "/mathhammer.html")
            self.end_headers()
            return
        if path == "/data.js":
            self._send(200, self.data_js, "application/javascript; charset=utf-8")
            return
        super().do_GET()

    def do_POST(self):
        routes = {"/api/matchup": compute, "/api/options": options, "/api/matrix": matrix,
                  "/api/allocate": allocate,
                  "/api/newrecruit": lambda db, p: load_lists(db, list(p.get("urls") or [])[:2])}
        if self.path not in routes:
            self._send(404, b'{"error": "not found"}', "application/json")
            return
        try:
            length = int(self.headers.get("Content-Length", 0))
            payload = json.loads(self.rfile.read(length) or b"{}")
            key = self.path + json.dumps(payload, sort_keys=True) if self.path in CACHED else None
            with self.lock:
                body = self.results.get(key) if key else None
                if body is not None:
                    self.results.move_to_end(key)
            if body is None:
                body = json.dumps(routes[self.path](self.db, payload)).encode("utf-8")
                if key:
                    with self.lock:
                        self.results[key] = body
                        while len(self.results) > CACHE_SIZE:
                            self.results.popitem(last=False)
            self._send(200, body, "application/json")
        except (ApiError, KeyError, ValueError) as e:
            self._send(400, json.dumps({"error": str(e)}).encode("utf-8"), "application/json")
        except Exception as e:  # report engine errors to the page instead of dropping the request
            traceback.print_exc()
            self._send(500, json.dumps({"error": f"{type(e).__name__}: {e}"}).encode("utf-8"), "application/json")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args()
    root = default_root()
    Handler.db = Database(root)
    Handler.data_js = bundle_text(root).encode("utf-8")
    threading.Thread(target=preload, args=(Handler.db,), daemon=True).start()
    server = ThreadingHTTPServer(("127.0.0.1", args.port), partial(Handler, directory=str(UI)))
    url = f"http://127.0.0.1:{args.port}/"
    print(f"UWUr UI on {url}  (Ctrl+C to stop)")
    if not args.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
