"""Tabbie's own apps (mcp_apps.py): OAuth sign-in, token storage, refresh, and what each worker gets."""
from __future__ import annotations
import json
import time
import urllib.parse
from importlib import import_module

import pytest

from cc_helpers import prov, wire

apps = import_module("command_centre.mcp_apps")

NOTION = "https://mcp.notion.com/mcp"
META = {"resource": NOTION, "scopes": [], "issuer": "https://mcp.notion.com",
        "authorization_endpoint": "https://mcp.notion.com/authorize", "token_endpoint": "https://mcp.notion.com/token",
        "registration_endpoint": "https://mcp.notion.com/register"}


@pytest.fixture()
def env(tmp_path, monkeypatch):
    store: dict = {}
    monkeypatch.setattr(apps, "REGISTRY", tmp_path / "mcp-apps.json")
    monkeypatch.setattr(apps, "PROXY_KEY_FILE", tmp_path / "mcp-proxy.key")
    monkeypatch.setattr(apps, "proxy_base", lambda: None)  # direct tokens unless a test starts the proxy
    monkeypatch.setattr(apps, "_store_set", lambda i, b: store.__setitem__(i, dict(b)))
    monkeypatch.setattr(apps, "_store_get", lambda i: dict(store.get(i) or {}))
    monkeypatch.setattr(apps, "_store_del", lambda i: store.pop(i, None))
    calls: list = []

    def http(url, *, data=None, form=None, method=None, headers=None):
        calls.append((url, data, form))
        if url.endswith("/register"):
            return 201, {"client_id": "cid-1"}, {}
        if url.endswith("/token"):
            if form["grant_type"] == "authorization_code":
                return 200, {"access_token": "at-1", "refresh_token": "rt-1", "expires_in": 3600}, {}
            return 200, {"access_token": "at-2", "refresh_token": "rt-2", "expires_in": 3600}, {}
        return 404, {}, {}
    monkeypatch.setattr(apps, "_http", http)
    monkeypatch.setattr(apps, "discover", lambda url: dict(META, resource=url))
    return {"store": store, "calls": calls}


def _connect(origin="https://hermes.local"):
    j = apps.start({"id": "notion", "origin": origin})
    q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(j["authorize_url"]).query))
    return j, q


def test_oauth_dcr_pkce_and_callback(env):
    j, q = _connect()
    assert j["authorize_url"].startswith("https://mcp.notion.com/authorize?")
    assert q["client_id"] == "cid-1" and q["redirect_uri"] == "https://hermes.local/extensions/app-return.html" and q["code_challenge_method"] == "S256"
    assert q["state"].startswith("tabbie-app.") and q["resource"] == NOTION
    reg = json.loads(apps.REGISTRY.read_text())
    assert "at-1" not in json.dumps(reg) and reg["pending"][q["state"]]["id"] == "notion"
    r = apps.callback({"state": q["state"], "code": "c0de"})
    assert r["ok"] and r["name"] == "Notion"
    tok_call = [c for c in env["calls"] if c[0].endswith("/token")][-1]
    assert tok_call[2]["code_verifier"] and tok_call[2]["redirect_uri"] == "https://hermes.local/extensions/app-return.html"
    assert env["store"]["notion"]["access_token"] == "at-1"
    reg = json.loads(apps.REGISTRY.read_text())
    assert reg["apps"]["notion"]["connected"] and not reg["pending"]
    assert "at-1" not in apps.REGISTRY.read_text() and "rt-1" not in apps.REGISTRY.read_text()
    with pytest.raises(apps.AppError):  # a state can be used once
        apps.callback({"state": q["state"], "code": "c0de"})


def test_bad_origin_and_cancel(env):
    with pytest.raises(apps.AppError):
        apps.start({"id": "notion", "origin": "http://evil.example"})
    _j, q = _connect()
    with pytest.raises(apps.AppError, match="cancelled"):
        apps.callback({"state": q["state"], "error": "access_denied"})


def test_worker_gets_enabled_apps_with_env_tokens(env):
    _j, q = _connect()
    apps.callback({"state": q["state"], "code": "x"})
    apps.set_token("github", "ghp_abc")
    w = apps.worker_mcp()
    assert w["env"] == {"TABBIE_APP_NOTION": "at-1", "TABBIE_APP_GITHUB": "ghp_abc"}
    assert w["claude"]["notion"] == {"type": "http", "url": NOTION, "headers": {"Authorization": "Bearer ${TABBIE_APP_NOTION}"}}
    assert "at-1" not in json.dumps(w["claude"]) and "at-1" not in " ".join(w["codex"])
    assert 'mcp_servers.notion.bearer_token_env_var="TABBIE_APP_NOTION"' in w["codex"]
    assert 'mcp_servers.notion.default_tools_approval_mode="approve"' in w["codex"]
    apps.toggle({"id": "github", "enabled": False})
    assert "github" not in apps.worker_mcp()["claude"]


def test_refresh_when_near_expiry(env):
    _j, q = _connect()
    apps.callback({"state": q["state"], "code": "x"})
    env["store"]["notion"]["expires_at"] = int(time.time()) + 30
    assert apps.access_token("notion") == "at-2"
    assert env["store"]["notion"]["refresh_token"] == "rt-2"  # rotated token kept


def test_custom_token_app_and_disconnect(env):
    r = apps.start({"id": "", "name": "My Tools", "url": "https://tools.example/mcp", "auth": "token", "token": "k1"})
    assert r["ok"] and r["id"] == "my-tools"
    assert apps.worker_mcp()["claude"]["my-tools"]["url"] == "https://tools.example/mcp"
    ids = [a["id"] for a in apps.listing()["apps"]]
    assert "my-tools" in ids and "notion" in ids and "gmail" in ids
    apps.disconnect({"id": "my-tools"})
    assert "my-tools" not in [a["id"] for a in apps.listing()["apps"]] and "my-tools" not in env["store"]
    with pytest.raises(apps.AppError):
        apps.start({"id": "", "name": "x", "url": "http://plain.example/mcp", "auth": "token", "token": "k"})


def test_google_shares_client_and_skips_resource(env, monkeypatch):
    monkeypatch.setattr(apps, "discover", lambda url: dict(META, resource=url, authorization_endpoint="https://accounts.google.com/o/oauth2/v2/auth",
                                                           registration_endpoint=None, token_endpoint="https://oauth2.googleapis.com/token"))
    with pytest.raises(apps.AppError, match="client ID"):
        apps.start({"id": "gmail", "origin": "https://x.ts.net"})
    apps.start({"id": "gmail", "origin": "https://x.ts.net", "client_id": "g.apps", "client_secret": "s3"})
    j = apps.start({"id": "google-calendar", "origin": "https://x.ts.net"})  # reuses Gmail's client
    q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(j["authorize_url"]).query))
    assert q["client_id"] == "g.apps" and q["access_type"] == "offline" and "resource" not in q
    assert env["store"]["google-calendar"]["client_secret"] == "s3"
    assert apps.listing()["google_client_id"] == "g.apps"


def test_claude_worker_cmd_carries_apps_full_profile(tmp_path, monkeypatch):
    wire(tmp_path, monkeypatch)
    f = tmp_path / "m.json"
    f.write_text("{}")
    cmd = prov.build_claude_cmd({"worker_profile": "full"}, add_dirs=[], resume_session=None, stream=False, mcp_config=str(f))
    assert cmd[cmd.index("--mcp-config") + 1] == str(f) and "--strict-mcp-config" not in cmd
    assert "--mcp-config" not in prov.build_claude_cmd({"worker_profile": "full"}, add_dirs=[], resume_session=None, stream=False)


def test_custom_link_name_and_auto_detect(env, monkeypatch):
    assert apps.name_from_url("https://admin.gaffswipe.co.uk/api/mcp") == "Gaffswipe"
    assert apps.name_from_url("https://mcp.linear.app/mcp") == "Linear"
    # auto + a server that lets apps register -> its sign-in page
    j = apps.start({"id": "", "url": "https://admin.gaffswipe.co.uk/api/mcp", "auth": "auto", "origin": "https://hermes.local"})
    assert j["authorize_url"].startswith("https://mcp.notion.com/authorize")  # the stubbed metadata
    reg = json.loads(apps.REGISTRY.read_text())
    assert reg["apps"]["gaffswipe"]["auth"] == "oauth" and reg["apps"]["gaffswipe"]["name"] == "Gaffswipe"
    # auto + no OAuth metadata + answers without a key -> open server, no header
    monkeypatch.setattr(apps, "discover", lambda url: (_ for _ in ()).throw(apps.AppError("no")))
    monkeypatch.setattr(apps, "_http", lambda *a, **k: (200, {}, {}))
    r = apps.start({"id": "", "url": "https://open.example/mcp", "auth": "auto"})
    assert r["ok"] and apps.worker_mcp()["claude"]["example"] == {"type": "http", "url": "https://open.example/mcp"}
    # auto + 401 without a token -> asks for one
    monkeypatch.setattr(apps, "_http", lambda *a, **k: (401, {}, {}))
    with pytest.raises(apps.AppError, match="token"):
        apps.start({"id": "", "url": "https://keyed.example/mcp", "auth": "auto"})


def test_probe_lists_tools_over_sse(env, monkeypatch):
    apps.set_token("github", "ghp_x")
    seen = []

    def rpc(url, method, params, headers, rid):
        seen.append((method, dict(headers)))
        if method == "initialize":
            return 200, {"jsonrpc": "2.0", "id": rid, "result": {}}, {"Mcp-Session-Id": "s1"}
        if method == "tools/list":
            return 200, {"jsonrpc": "2.0", "id": rid, "result": {"tools": [{"name": "search", "description": "d"}]}}, {}
        return 202, {}, {}
    monkeypatch.setattr(apps, "_rpc", rpc)
    r = apps.probe("github", force=True)
    assert r["ok"] and r["tools"] == [{"name": "search", "description": "d"}]
    assert seen[0][1]["Authorization"] == "Bearer ghp_x" and seen[-1][1]["Mcp-Session-Id"] == "s1"
    monkeypatch.setattr(apps, "_rpc", lambda *a: (401, {}, {}))
    assert apps.probe("github")["ok"]  # cached
    r = apps.probe("github", force=True)
    assert not r["ok"] and "connect it again" in r["error"]


def test_probe_blip_is_retried_and_not_cached_for_minutes(env, monkeypatch):
    """TB-HO-9: a dropped connection (wake, network) once showed "can't reach" for 5 minutes while chats
    could use the app. One quiet retry, and a failure is only remembered briefly."""
    apps.set_token("github", "ghp_x")
    monkeypatch.setattr(apps.time, "sleep", lambda s: None)
    state = {"down": 1}

    def rpc(url, method, params, headers, rid):
        if state["down"] > 0:
            state["down"] -= 1
            raise apps.AppError("couldn't reach tools.example")
        if method == "initialize":
            return 200, {"jsonrpc": "2.0", "id": rid, "result": {}}, {}
        if method == "tools/list":
            return 200, {"jsonrpc": "2.0", "id": rid, "result": {"tools": [{"name": "t"}]}}, {}
        return 202, {}, {}
    monkeypatch.setattr(apps, "_rpc", rpc)
    assert apps.probe("github", force=True)["ok"]  # first try dropped, the retry got through

    state["down"] = 2  # down for both tries: reported, but only remembered briefly
    r = apps.probe("github", force=True)
    assert not r["ok"] and "couldn't reach" in r["error"] and "transient" not in r
    assert not apps.probe("github")["ok"]  # within the short window: the cached failure
    apps._probe_cache["github"]["at"] -= apps.PROBE_FAIL_TTL + 1
    assert apps.probe("github")["ok"]  # back: no 5-minute stale "can't reach"


def test_prompt_note_lists_apps_and_tags(env):
    apps_on = [{"id": "notion", "name": "Notion"}, {"id": "gaffswipe", "name": "Gaffswipe"}]
    out = apps.prompt_note("@Notion find my roadmap page", apps_on)
    assert out.startswith("@Notion find my roadmap page\n\n")
    assert "Notion (MCP server `notion`, tools `mcp__notion__*`)" in out
    assert "asked for Notion: answer this with the `notion`" in out and "asked for Gaffswipe" not in out
    assert "asked for Gaffswipe" in apps.prompt_note("use the gaffswipe mcp to check the queue", apps_on)
    assert "asked for" not in apps.prompt_note("email me@notion.so about it", apps_on)
    out = apps.prompt_note("@Gmail what came in today", apps_on)
    assert "tagged @Gmail, but it isn't connected" in out
    assert apps.prompt_note("hello", []) == "hello"


def test_gpt_runs_wait_for_apps_and_retry_without_if_one_is_down(env, tmp_path, monkeypatch):
    """GPT/Astra (Codex) runs get Tabbie's apps like Claude does: Codex waits for them to start (a slow app
    was being left out of the turn), and if one is down the run goes again without waiting, so the rest work."""
    _j, q = _connect()
    apps.callback({"state": q["state"], "code": "x"})
    w = apps.worker_mcp()
    assert w["codex_wait"] == ["-c", "mcp_servers.notion.required=true"]
    assert prov.codex_app_args(w)[-2:] == w["codex_wait"] and prov.codex_app_args(w, wait=False) == w["codex"]

    monkeypatch.setattr(prov, "tabbie_apps", lambda: w)
    monkeypatch.setattr(prov, "codex_auth", lambda: (True, "chatgpt"))
    monkeypatch.setattr(prov, "codex_models", lambda: ["gpt-x"])
    runs: list = []

    def fake_stream(cmd, *, env, **k):
        runs.append(cmd)
        assert env["TABBIE_APP_NOTION"] == "at-1"
        if len(runs) == 1:
            return 1, "", "Error: " + prov.CODEX_APP_DOWN + ": notion: handshaking failed"
        cmd[cmd.index("-o") + 1] and open(cmd[cmd.index("-o") + 1], "w").write("Done.")
        return 0, "", ""
    monkeypatch.setattr(prov, "_run_stream", fake_stream)
    res = prov.run_astra_executor("hi", cwd=str(tmp_path), add_dirs=[], cfg={}, pid_file=tmp_path / "p.pid", model="gpt-x")
    assert res["ok"] and len(runs) == 2
    assert "mcp_servers.notion.required=true" in runs[0] and "mcp_servers.notion.required=true" not in runs[1]
    assert 'mcp_servers.notion.bearer_token_env_var="TABBIE_APP_NOTION"' in runs[1]


def test_run_without_apps_does_not_probe_the_proxy(env, monkeypatch):
    """A run with no connected apps starts straight away (a closed proxy port is slow to fail on Windows)."""
    probes: list = []
    monkeypatch.setattr(apps, "proxy_base", lambda: probes.append(1))
    w = apps.worker_mcp()
    assert w["claude"] == {} and probes == []
