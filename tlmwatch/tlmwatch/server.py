"""Stdlib HTTP server: JSON API plus the single-page console."""
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

from . import api, store
from .config import load_config

PAGE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "console.html")
CSP = ("default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
       "connect-src 'self'; img-src data:; base-uri 'none'; form-action 'none'")


def _int(q, key, default=None):
    v = q.get(key, [None])[0]
    if v is None or v == "":
        return default
    try:
        return int(float(v))
    except ValueError:
        raise ValueError("%s must be a number" % key)


class Handler(BaseHTTPRequestHandler):
    server_version = "tlmwatch"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        if self.server.verbose:
            super().log_message(fmt, *args)

    def _send(self, status, body, ctype, extra=None):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, obj, status=200):
        self._send(status, json.dumps(obj, separators=(",", ":")), "application/json; charset=utf-8")

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        url = urlparse(self.path)
        q = parse_qs(url.query)
        try:
            if url.path in ("/", "/index.html"):
                with open(PAGE, "rb") as fh:
                    return self._send(200, fh.read(), "text/html; charset=utf-8",
                                      {"Content-Security-Policy": CSP})
            if not url.path.startswith("/api/"):
                return self._json({"error": "not found"}, 404)
            con = store.connect(self.server.db, readonly=True)
            try:
                return self._api(url.path, q, con)
            finally:
                con.close()
        except ValueError as e:
            return self._json({"error": str(e)}, 400)
        except Exception as e:  # keep the console alive on unexpected errors
            return self._json({"error": "internal error: %s" % type(e).__name__}, 500)

    def _api(self, path, q, con):
        cfg = self.server.cfg
        g = lambda k: (q.get(k, [None])[0] or None)
        if path == "/api/health":
            return self._json({"ok": True})
        if path == "/api/summary":
            return self._json(api.summary(con))
        if path == "/api/fleet":
            return self._json(api.fleet(con, cfg))
        if path == "/api/incidents":
            sev = g("severity")
            if sev and sev not in ("red", "yellow"):
                raise ValueError("severity must be red or yellow")
            return self._json({"incidents": api.incidents(
                con, sc=g("sc"), ch=g("ch"), severity=sev,
                since=_int(q, "since"), until=_int(q, "until"), limit=_int(q, "limit"))})
        if path == "/api/series":
            sc, ch = g("sc"), g("ch")
            if not sc or not ch:
                raise ValueError("sc and ch are required")
            known = con.execute("SELECT 1 FROM samples WHERE sc=? AND ch=? LIMIT 1", (sc, ch)).fetchone()
            if not known:
                return self._json({"error": "unknown series"}, 404)
            mp = max(50, min(5000, _int(q, "max_points", 1200)))
            return self._json(api.series(con, cfg, sc, ch, _int(q, "start"), _int(q, "end"), mp))
        return self._json({"error": "not found"}, 404)


def make_server(db, host="127.0.0.1", port=8080, cfg=None, verbose=False):
    if not os.path.exists(db):
        raise FileNotFoundError("database not found: %s (run `tlmwatch demo` or `tlmwatch ingest` first)" % db)
    srv = ThreadingHTTPServer((host, port), Handler)
    srv.db = db
    srv.cfg = cfg or load_config()
    srv.verbose = verbose
    return srv


def serve(db, host, port, cfg=None):
    srv = make_server(db, host, port, cfg, verbose=True)
    print("tlmwatch console on http://%s:%d/  (db: %s)  Ctrl-C to stop"
          % (host, srv.server_address[1], db))
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


def start_background(db, cfg=None):
    """Start on an ephemeral port in a thread (used by tests). Returns (srv, base_url)."""
    srv = make_server(db, "127.0.0.1", 0, cfg)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, "http://127.0.0.1:%d" % srv.server_address[1]
