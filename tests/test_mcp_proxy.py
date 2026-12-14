"""Tabbie's local MCP proxy (mcp_proxy.py): workers get a run key, never the app's token, and the proxy adds
the live token per request. Regression: Jazz kills the old access token on refresh, so a token handed to a
Claude run died when a GPT run refreshed it (and vice versa), and the session asked to sign in again."""
from __future__ import annotations
import json
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import import_module

import pytest

import cc_helpers  # noqa: F401  (registers the command_centre package)

apps = import_module("command_centre.mcp_apps")
proxy = import_module("command_centre.mcp_proxy")


class Upstream(BaseHTTPRequestHandler):
    """A Jazz-like MCP server: only the newest access token works; tools/list answers as an event stream."""
    live = {"tok": "at-1"}
    seen: list = []

    def log_message(self, *a):
        pass

    def _go(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n) if n else b""
        Upstream.seen.append({"auth": self.headers.get("Authorization"), "sid": self.headers.get("Mcp-Session-Id"),
                              "method": self.command, "body": body})
        if self.headers.get("Authorization") != "Bearer " + Upstream.live["tok"]:
            self.send_response(401)
            self.send_header("WWW-Authenticate", 'Bearer resource_metadata="https://x/.well-known/oauth-protected-resource"')
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        msg = json.loads(body or b"{}")
        if msg.get("method") == "tools/list":
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for i in range(3):
                self.wfile.write(f"data: {json.dumps({'jsonrpc': '2.0', 'id': msg['id'], 'part': i})}\n\n".encode())
                self.wfile.flush()
            return
        raw = json.dumps({"jsonrpc": "2.0", "id": msg.get("id"), "result": {"ok": True}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Mcp-Session-Id", "sess-1")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    do_POST = do_GET = do_DELETE = _go


@pytest.fixture()
def rig(tmp_path, monkeypatch):
    store = {"jazz": {"access_token": "at-1", "refresh_token": "rt-1", "expires_at": int(time.time()) + 3600}}
    refreshes: list = []
    monkeypatch.setattr(apps, "REGISTRY", tmp_path / "mcp-apps.json")
    monkeypatch.setattr(apps, "PROXY_KEY_FILE", tmp_path / "mcp-proxy.key")
    monkeypatch.setattr(apps, "_store_set", lambda i, b: store.__setitem__(i, dict(b)))
    monkeypatch.setattr(apps, "_store_get", lambda i: dict(store.get(i) or {}))

    def http(url, *, data=None, form=None, method=None, headers=None):  # the token endpoint: rotates both tokens
        assert form["grant_type"] == "refresh_token"
        if form["refresh_token"] != store["jazz"]["refresh_token"] or form["refresh_token"] == "rt-revoked":
            return 400, {"error": "invalid_grant"}, {}
        n = len(refreshes) + 2
        refreshes.append(form["refresh_token"])
        Upstream.live["tok"] = f"at-{n}"  # the old access token dies now, like Jazz
        return 200, {"access_token": f"at-{n}", "refresh_token": f"rt-{n}", "expires_in": 3600}, {}
    monkeypatch.setattr(apps, "_http", http)
    Upstream.live["tok"], Upstream.seen = "at-1", []
    up = ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
    up.daemon_threads = True
    threading.Thread(target=up.serve_forever, daemon=True).start()
    apps.write_json(apps.REGISTRY, {"apps": {"jazz": {"name": "Jazz", "url": f"http://127.0.0.1:{up.server_port}/api/mcp",
                                                       "auth": "oauth", "connected": True, "enabled": True,
                                                       "client_id": "cid", "token_endpoint": "https://jazz/oauth/token"}}})
    px = proxy.serve("127.0.0.1", 0)
    threading.Thread(target=px.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{px.server_port}"
    monkeypatch.setattr(apps, "proxy_base", lambda: base)
    proxy._tok_cache.clear()
    yield {"store": store, "base": base, "refreshes": refreshes}
    px.shutdown()
    up.shutdown()
    proxy._tok_cache.clear()


def _call(base, app, key, method="initialize", sid=None):
    h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream", "Authorization": "Bearer " + key}
    if sid:
        h["Mcp-Session-Id"] = sid
    req = urllib.request.Request(f"{base}/mcp/{app}", data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": method}).encode(),
                                 headers=h, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, dict(r.headers), r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read().decode()


def test_workers_get_the_proxy_and_a_run_key_not_the_token(rig):
    w = apps.worker_mcp()
    key = w["env"]["TABBIE_APP_JAZZ"]
    assert key.startswith("tpx1.") and "at-1" not in json.dumps(w)
    assert w["claude"]["jazz"]["url"] == rig["base"] + "/mcp/jazz"
    assert f'mcp_servers.jazz.url="{rig["base"]}/mcp/jazz"' in w["codex"]
    assert apps.check_run_key("jazz", key) and not apps.check_run_key("notion", key)
    assert not apps.check_run_key("jazz", apps.run_key("jazz", ttl=-5))  # expired
    assert not apps.check_run_key("jazz", key[:-2] + "xx")


def test_claude_session_survives_a_gpt_run_refreshing_the_token(rig):
    """The bug: run A (Claude) holds a session; run B (GPT) refreshes, Jazz kills the old token. Through the
    proxy both keep working, with one refresh, and the worker's run key never reaches the app."""
    claude_key, gpt_key = apps.worker_mcp()["env"]["TABBIE_APP_JAZZ"], apps.worker_mcp()["env"]["TABBIE_APP_JAZZ"]
    st, h, body = _call(rig["base"], "jazz", claude_key)
    assert st == 200 and h.get("Mcp-Session-Id") == "sess-1" and json.loads(body)["result"]["ok"]
    rig["store"]["jazz"]["expires_at"] = int(time.time()) + 30   # near expiry: the GPT run's call refreshes
    proxy._tok_cache.clear()
    assert _call(rig["base"], "jazz", gpt_key)[0] == 200
    assert Upstream.live["tok"] == "at-2" and rig["refreshes"] == ["rt-1"]
    st, _h, _b = _call(rig["base"], "jazz", claude_key, sid="sess-1")   # Claude's session goes on
    assert st == 200 and Upstream.seen[-1]["auth"] == "Bearer at-2" and Upstream.seen[-1]["sid"] == "sess-1"
    assert all(not (s["auth"] or "").startswith("Bearer tpx1") for s in Upstream.seen)


def test_a_401_refreshes_once_and_retries(rig):
    """Another process refreshed behind this one's back (or the token was revoked early): a 401 renews the
    token and the same request goes again; the caller never sees the 401."""
    key = apps.worker_mcp()["env"]["TABBIE_APP_JAZZ"]
    assert _call(rig["base"], "jazz", key)[0] == 200          # caches at-1
    Upstream.live["tok"] = "at-dead"                         # at-1 refused upstream
    st, _h, _b = _call(rig["base"], "jazz", key)
    assert st == 200 and rig["refreshes"] == ["rt-1"] and Upstream.seen[-1]["auth"] == "Bearer at-2"


def test_event_streams_pass_through(rig):
    key = apps.worker_mcp()["env"]["TABBIE_APP_JAZZ"]
    st, h, body = _call(rig["base"], "jazz", key, method="tools/list")
    assert st == 200 and h["Content-Type"].startswith("text/event-stream") and body.count("data:") == 3


def test_bad_key_and_signed_out_are_403_not_401(rig):
    """A 401 would make Claude Code / Codex start their own sign-in against the local address."""
    assert _call(rig["base"], "jazz", "tpx1.9999999999.nope")[0] == 403
    assert _call(rig["base"], "notion", apps.run_key("notion"))[0] == 404  # not connected
    key = apps.worker_mcp()["env"]["TABBIE_APP_JAZZ"]
    Upstream.live["tok"] = "at-dead"
    rig["store"]["jazz"]["refresh_token"] = "rt-revoked"      # refresh will be refused: really signed out
    proxy._tok_cache.clear()
    st, h, body = _call(rig["base"], "jazz", key)
    assert st == 403 and "signed out" in body and "WWW-Authenticate" not in h


def test_access_token_failed_only_refreshes_the_refused_token(rig):
    assert apps.access_token("jazz", failed="at-old") == "at-1" and rig["refreshes"] == []
    assert apps.access_token("jazz", failed="at-1") == "at-2" and rig["refreshes"] == ["rt-1"]
    assert apps.access_token("jazz", failed="at-1") == "at-2" and rig["refreshes"] == ["rt-1"]  # already renewed


def test_proxy_down_falls_back_to_direct_tokens(rig, monkeypatch):
    monkeypatch.setattr(apps, "proxy_base", lambda: None)
    w = apps.worker_mcp()
    assert w["env"]["TABBIE_APP_JAZZ"] == "at-1" and w["claude"]["jazz"]["url"].endswith("/api/mcp")
