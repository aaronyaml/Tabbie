"""Tabbie's local MCP proxy: workers reach connected apps through here, never with the app's own token.

  127.0.0.1:8795/mcp/<app id>   POST / GET (event stream) / DELETE, passed to the app's MCP address with the
                                current access token (mcp_apps.access_token: refreshed near expiry, one refresh
                                at a time across processes). The worker's Authorization is a run key
                                (mcp_apps.run_key), checked here and never sent on.
  /health                       {"ok", "service": "tabbie-mcp-proxy"} (no data)

Why: a token handed to a run went stale. Jazz kills the old access token the moment it is refreshed, so when a
GPT run refreshed it a running Claude session lost the app (and the other way round), and every run longer
than the token's life (Jazz: 1 h) asked to sign in again. Here the token is fresh on every request, and a 401
refreshes once and retries. Started by the sidecar (ai.hermes.cc-sidecar) on its own thread.
"""
from __future__ import annotations

import json
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from . import mcp_apps

PATH_RX = re.compile(r"^/mcp/([a-z][a-z0-9-]{1,31})/?$")
FORWARD = ("Content-Type", "Accept", "Mcp-Session-Id", "MCP-Protocol-Version", "Last-Event-ID")
BACK = ("Content-Type", "Mcp-Session-Id", "Cache-Control")
MAX_BODY = 16 * 1024 * 1024
UPSTREAM_TIMEOUT = 900   # per read: a tool can take minutes; an idle event stream just ends and is re-opened
TOKEN_CACHE_S = 30       # shorter than REFRESH_EARLY, so a cached token is never used past its expiry
_tok_cache: dict[str, tuple[str, float]] = {}
_tok_lock = threading.Lock()


def _token(app_id: str, failed: str | None = None) -> str | None:
    now = time.time()
    if failed is None:
        hit = _tok_cache.get(app_id)
        if hit and now - hit[1] < TOKEN_CACHE_S:
            return hit[0]
    with _tok_lock:
        tok = mcp_apps.access_token(app_id, failed=failed)
    if tok:
        _tok_cache[app_id] = (tok, time.time())
    else:
        _tok_cache.pop(app_id, None)
    return tok


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):  # a redirect would drop the body (POST -> GET): hand it back instead
        return None


_opener = urllib.request.build_opener(_NoRedirect)


def _open(url: str, method: str, body: bytes | None, headers: dict, tok: str | None):
    h = dict(headers)
    if tok:
        h["Authorization"] = "Bearer " + tok
    req = urllib.request.Request(url, data=body if method == "POST" else None, headers=h, method=method)
    try:
        return _opener.open(req, timeout=UPSTREAM_TIMEOUT)
    except urllib.error.HTTPError as e:
        return e


class Handler(BaseHTTPRequestHandler):
    server_version = "tabbie-mcp-proxy/1"

    def log_message(self, *a):
        pass

    def _json(self, code: int, body: dict) -> None:
        raw = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if urlsplit(self.path).path == "/health":
            return self._json(200, {"ok": True, "service": "tabbie-mcp-proxy"})
        self._proxy("GET")

    def do_POST(self):
        self._proxy("POST")

    def do_DELETE(self):
        self._proxy("DELETE")

    def _proxy(self, method: str) -> None:
        m = PATH_RX.match(urlsplit(self.path).path)
        if not m:
            return self._json(404, {"error": "not found"})
        app_id = m.group(1)
        got = (self.headers.get("Authorization") or "").removeprefix("Bearer ").strip()
        if not mcp_apps.check_run_key(app_id, got):
            return self._json(403, {"error": "not a Tabbie run key for this app"})
        a = (mcp_apps._load().get("apps") or {}).get(app_id) or {}
        if not (a.get("connected") and a.get("enabled", True) and a.get("url")):
            return self._json(404, {"error": f"{app_id} isn't connected in Tabbie (Connections)"})
        n = int(self.headers.get("Content-Length") or 0)
        if n < 0 or n > MAX_BODY:
            return self._json(413, {"error": "too large"})
        body = self.rfile.read(n) if n else None
        fwd = {k: self.headers[k] for k in FORWARD if self.headers.get(k)}
        fwd["User-Agent"] = "Tabbie-MCP/1"
        tok = None
        if a.get("auth") != "none":
            tok = _token(app_id)
            if not tok:
                return self._signed_out(a, app_id)
        try:
            r = _open(a["url"], method, body, fwd, tok)
            if r.status == 401 and tok:  # refused: refresh once (unless another run already did) and go again
                r.close()
                tok2 = _token(app_id, failed=tok)
                if not tok2:
                    return self._signed_out(a, app_id)
                r = _open(a["url"], method, body, fwd, tok2)
                if r.status == 401:
                    r.close()
                    return self._signed_out(a, app_id)
        except (urllib.error.URLError, OSError, ValueError) as exc:
            sys.stderr.write(f"mcp-proxy: {app_id} {method}: {type(exc).__name__}\n")
            return self._json(502, {"error": f"couldn't reach {urlsplit(a['url']).netloc}"})
        try:
            self._relay(r)
        except (BrokenPipeError, ConnectionResetError, TimeoutError, OSError):
            pass  # the worker hung up (or the stream went idle): nothing to tell anyone
        finally:
            r.close()

    def _signed_out(self, a: dict, app_id: str) -> None:
        # 403, not 401: a 401 makes Claude Code / Codex start their own sign-in against this local address
        name = a.get("name") or app_id
        return self._json(403, {"error": f"{name} is signed out in Tabbie: reconnect it in Connections"})

    def _relay(self, r) -> None:
        self.send_response(r.status)
        for k in BACK:
            v = r.headers.get(k)
            if v:
                self.send_header(k, v)
        length = r.headers.get("Content-Length")
        if length:
            self.send_header("Content-Length", length)
        self.send_header("Connection", "close")
        self.end_headers()
        while True:
            chunk = r.read1(65536) if hasattr(r, "read1") else r.read(65536)
            if not chunk:
                break
            self.wfile.write(chunk)
            self.wfile.flush()


def serve(host: str = mcp_apps.PROXY_HOST, port: int = mcp_apps.PROXY_PORT) -> ThreadingHTTPServer:
    ThreadingHTTPServer.allow_reuse_address = True
    srv = ThreadingHTTPServer((host, port), Handler)
    srv.daemon_threads = True
    return srv


def start_background() -> ThreadingHTTPServer | None:
    """Start the proxy on its own thread (the sidecar calls this). None if the port is taken."""
    try:
        srv = serve()
    except OSError as exc:
        sys.stderr.write(f"mcp-proxy: can't listen on {mcp_apps.PROXY_HOST}:{mcp_apps.PROXY_PORT}: {exc}\n")
        return None
    threading.Thread(target=srv.serve_forever, name="mcp-proxy", daemon=True).start()
    return srv
