"""Tabbie's own apps: MCP servers connected in Tabbie (Settings → Apps), given to every worker.

An app belongs to Tabbie, not to Claude Code or Codex: the user connects it once in Settings and
whichever worker runs (Claude Code, Codex/GPT, a hand-off) gets it, whatever model they picked.

  registry  STATE_DIR/mcp-apps.json: id, name, url, how it signs in, on/off, the OAuth client id and
            endpoints. Never a token or a client secret.
  tokens    the OS credential store (macOS Keychain service `tabbie-mcp`, account = app id): one JSON
            blob {access_token, refresh_token, expires_at, client_secret}. Never a file or a log.
  sign-in   oauth         MCP OAuth 2.1: discovery (protected-resource + authorization-server
                          metadata), Dynamic Client Registration, PKCE S256, refresh. Notion, Linear.
            oauth_client  same, with a client id (+ secret) the user makes (Google, Slack: no DCR).
            token         a pasted access token / PAT sent as a Bearer header (GitHub, Linear key).
            The OAuth redirect lands on RETURN_PATH on the address the user is on (same origin, so it
            works from the Mac, hermes.local or the tailnet address), which forwards code + state.
  workers   worker_mcp(): per run, each enabled app goes to the worker as Tabbie's local proxy
            (mcp_proxy.py, 127.0.0.1:8795/mcp/<id>, run by the sidecar) with a signed run key in
            TABBIE_APP_<ID>; the proxy adds the live token to every request and refreshes it on expiry
            or a 401 (one refresh at a time across processes: Notion and Jazz rotate refresh tokens,
            and Jazz kills the old access token on refresh). Proxy down: the token itself goes in
            TABBIE_APP_<ID>, as before. Claude Code gets {"type":"http","url",headers:{Authorization:"Bearer
            ${TABBIE_APP_<ID>}"}} in --mcp-config (expanded by Claude Code); Codex gets
            -c mcp_servers.<id>.url / bearer_token_env_var. The token is never in argv or a file.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import secrets as pysecrets
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from .common import STATE_DIR, write_json

REGISTRY = Path(os.environ.get("TABBIE_APPS_FILE") or STATE_DIR / "mcp-apps.json")  # tests: a temp file
KEYCHAIN_SERVICE = "tabbie-mcp"
STATE_PREFIX = "tabbie-app."
RETURN_PATH = "/extensions/app-return.html"  # webui-extension/app-return.html: hands the code to /apps/callback
PENDING_TTL = 900
HTTP_TIMEOUT = 8
REFRESH_EARLY = 120
ID_RX = re.compile(r"^[a-z][a-z0-9-]{1,31}$")
_lock = threading.RLock()
_refresh_lock = threading.Lock()

GOOGLE_HELP = ("Google needs your own sign-in client: in Google Cloud Console make a project, enable the "
               "{api} API, then Credentials → Create OAuth client → Web application, and add the "
               "redirect URI below as an authorised redirect URI. Paste the client ID and secret here.")

# Official remote MCP servers (checked 2026-12). auth: oauth (works for any app through DCR),
# oauth_client (user brings a client id/secret), token (paste a key).
CATALOG: dict[str, dict] = {
    "notion": {"name": "Notion", "what": "Pages, databases and search", "url": "https://mcp.notion.com/mcp",
               "auth": "oauth", "site": "https://www.notion.so"},
    "linear": {"name": "Linear", "what": "Issues and projects", "url": "https://mcp.linear.app/mcp",
               "auth": "oauth", "site": "https://linear.app"},
    "gmail": {"name": "Gmail", "what": "Read, search and draft email", "url": "https://gmailmcp.googleapis.com/mcp/v1",
              "auth": "oauth_client", "group": "google", "help": GOOGLE_HELP.format(api="Gmail MCP and Gmail"),
              "site": "https://mail.google.com"},
    "google-calendar": {"name": "Google Calendar", "what": "Events and availability",
                        "url": "https://calendarmcp.googleapis.com/mcp/v1", "auth": "oauth_client", "group": "google",
                        "help": GOOGLE_HELP.format(api="Calendar MCP and Google Calendar"),
                        "site": "https://calendar.google.com"},
    "google-drive": {"name": "Google Drive", "what": "Files and folders", "url": "https://drivemcp.googleapis.com/mcp/v1",
                     "auth": "oauth_client", "group": "google", "help": GOOGLE_HELP.format(api="Drive MCP and Google Drive"),
                     "site": "https://drive.google.com"},
    "google-docs": {"name": "Google Docs", "what": "Read and write documents", "url": "https://docsmcp.googleapis.com/mcp/v1",
                    "auth": "oauth_client", "group": "google", "help": GOOGLE_HELP.format(api="Docs MCP and Google Docs"),
                    "site": "https://docs.google.com"},
    "github": {"name": "GitHub", "what": "Repos, issues and pull requests", "url": "https://api.githubcopilot.com/mcp/",
               "auth": "token", "help": "Paste a GitHub personal access token (github.com → Settings → Developer settings).",
               "site": "https://github.com"},
    "slack": {"name": "Slack", "what": "Channels and messages", "url": "https://mcp.slack.com/mcp", "auth": "oauth_client",
              "help": ("Slack only lets its own approved apps in: make an internal app at api.slack.com/apps, add "
                       "the redirect URI below as a redirect URL, then paste its client ID and secret."),
              "site": "https://slack.com"},
    "higgsfield": {"name": "Higgsfield", "what": "Images, video and audio", "url": "https://mcp.higgsfield.ai/mcp",
                   "auth": "oauth", "site": "https://higgsfield.ai"},
    "vercel": {"name": "Vercel", "what": "Deploys, logs and projects", "url": "https://mcp.vercel.com", "auth": "oauth",
               "site": "https://vercel.com"},
    "elevenlabs": {"name": "ElevenLabs", "what": "Voices, speech and sound", "url": "https://api.elevenlabs.io/v1/mcp",
                   "auth": "unavailable", "site": "https://elevenlabs.io",
                   "short": "Can't connect yet",
                   "note": "ElevenLabs only lets apps it already knows sign in, so Tabbie can't connect it yet."},
    "meta-ads": {"name": "Meta Ads", "what": "Facebook and Instagram ad accounts", "url": "https://mcp.facebook.com/ads",
                 "auth": "oauth", "site": "https://adsmanager.facebook.com",
                 "short": "Ad accounts only",
                 "note": "Ads only: Meta has no app server for posting to Instagram or Facebook yet."},
}


class AppError(Exception):
    """A message that's safe to show (never holds a token)."""


# --------------------------------------------------------------------------- registry

def _load() -> dict:
    try:
        d = json.loads(REGISTRY.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _save(d: dict) -> None:
    write_json(REGISTRY, d)


def env_name(app_id: str) -> str:
    return "TABBIE_APP_" + re.sub(r"[^A-Z0-9]", "_", app_id.upper())


# --------------------------------------------------------------------------- credential store

def _mp():
    from . import model_providers
    return model_providers


def _store_set(app_id: str, blob: dict) -> None:
    raw = json.dumps(blob, separators=(",", ":"))
    mp = _mp()
    if mp._use_security():
        r = mp._security(f"add-generic-password -U -s {mp._q(KEYCHAIN_SERVICE)} -a {mp._q(app_id)} "
                         f"-l {mp._q('Tabbie app: ' + app_id)} -w {mp._q(raw)}\n")
        if r.returncode != 0 or "error" in (r.stderr or "").lower():
            raise AppError("couldn't save the sign-in in the Keychain")
        return
    kr = mp._keyring()
    if not kr:
        raise AppError("no credential store: install the keyring package (bin/setup does)")
    kr.set_password(KEYCHAIN_SERVICE, app_id, raw)


def _store_get(app_id: str) -> dict:
    mp = _mp()
    raw = None
    if mp._use_security():
        try:
            r = subprocess.run(["security", "find-generic-password", "-s", KEYCHAIN_SERVICE, "-a", app_id, "-w"],
                               capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15)
            raw = r.stdout.strip() if r.returncode == 0 else None
        except (OSError, subprocess.SubprocessError):
            raw = None
    else:
        kr = mp._keyring()
        try:
            raw = kr.get_password(KEYCHAIN_SERVICE, app_id) if kr else None
        except Exception:
            raw = None
    try:
        d = json.loads(raw) if raw else {}
        return d if isinstance(d, dict) else {}
    except json.JSONDecodeError:
        return {}


def _store_del(app_id: str) -> None:
    mp = _mp()
    if mp._use_security():
        try:
            subprocess.run(["security", "delete-generic-password", "-s", KEYCHAIN_SERVICE, "-a", app_id],
                           capture_output=True, text=True, timeout=15)
        except (OSError, subprocess.SubprocessError):
            pass
        return
    kr = mp._keyring()
    try:
        if kr:
            kr.delete_password(KEYCHAIN_SERVICE, app_id)
    except Exception:
        pass


# --------------------------------------------------------------------------- HTTP

def _http(url: str, *, data: dict | None = None, form: dict | None = None, method: str | None = None,
          headers: dict | None = None) -> tuple[int, dict, dict]:
    """(status, json body or {}, headers). Never raises for an HTTP error status."""
    body = None
    h = {"Accept": "application/json", "User-Agent": "Tabbie-MCP/1"}
    if data is not None:
        body = json.dumps(data).encode()
        h["Content-Type"] = "application/json"
    elif form is not None:
        body = urllib.parse.urlencode(form).encode()
        h["Content-Type"] = "application/x-www-form-urlencoded"
    h.update(headers or {})
    req = urllib.request.Request(url, data=body, headers=h, method=method or ("POST" if body is not None else "GET"))
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as r:
            code, raw, hdrs = r.status, r.read(262144), dict(r.headers)
    except urllib.error.HTTPError as e:
        code, raw, hdrs = e.code, e.read(262144) if e.fp else b"", dict(e.headers or {})
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise AppError(f"couldn't reach {urllib.parse.urlsplit(url).netloc}") from e
    try:
        js = json.loads(raw.decode("utf-8", "replace")) if raw else {}
    except json.JSONDecodeError:
        js = {}
    return code, js if isinstance(js, dict) else {}, hdrs


def _well_known(base_url: str, name: str) -> list[str]:
    """RFC 8414 / 9728 locations: path-inserted first, then root."""
    p = urllib.parse.urlsplit(base_url)
    root = f"{p.scheme}://{p.netloc}"
    path = p.path.rstrip("/")
    out = [f"{root}/.well-known/{name}{path}"] if path else []
    return out + [f"{root}/.well-known/{name}"]


def discover(server_url: str) -> dict:
    """{resource, scopes, authorization_endpoint, token_endpoint, registration_endpoint, issuer}."""
    prm: dict = {}
    try:
        _code, _js, hdrs = _http(server_url, data={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "Tabbie", "version": "1"}}},
            headers={"Accept": "application/json, text/event-stream"})
        m = re.search(r'resource_metadata="([^"]+)"', hdrs.get("WWW-Authenticate") or hdrs.get("www-authenticate") or "")
        if m:
            _c, prm, _h = _http(m.group(1))
    except AppError:
        pass
    if not prm.get("authorization_servers"):
        for u in _well_known(server_url, "oauth-protected-resource"):
            c, js, _h = _http(u)
            if c == 200 and js.get("authorization_servers"):
                prm = js
                break
    issuer = (prm.get("authorization_servers") or [None])[0]
    if not issuer:
        p = urllib.parse.urlsplit(server_url)
        issuer = f"{p.scheme}://{p.netloc}"
    asm: dict = {}
    for u in _well_known(issuer, "oauth-authorization-server") + _well_known(issuer, "openid-configuration"):
        c, js, _h = _http(u)
        if c == 200 and js.get("authorization_endpoint") and js.get("token_endpoint"):
            asm = js
            break
    if not asm:
        raise AppError("this server doesn't publish an OAuth sign-in")
    return {"resource": prm.get("resource") or server_url, "scopes": list(prm.get("scopes_supported") or []),
            "issuer": asm.get("issuer") or issuer, "authorization_endpoint": asm["authorization_endpoint"],
            "token_endpoint": asm["token_endpoint"], "registration_endpoint": asm.get("registration_endpoint")}


def _is_google(endpoint: str) -> bool:
    return urllib.parse.urlsplit(endpoint).netloc.endswith("google.com")


# --------------------------------------------------------------------------- listing

def _app_entry(app_id: str, reg: dict) -> dict:
    a = reg.get("apps", {}).get(app_id) or {}
    cat = CATALOG.get(app_id) or {}
    return {"id": app_id, "name": a.get("name") or cat.get("name") or app_id, "what": cat.get("what") or a.get("what") or "",
            "url": a.get("url") or cat.get("url"), "auth": a.get("auth") or cat.get("auth"), "help": cat.get("help"),
            "note": cat.get("note"), "short": cat.get("short"), "site": cat.get("site"), "group": cat.get("group"),
            "connected": bool(a.get("connected")), "enabled": bool(a.get("enabled", True)),
            "custom": app_id not in CATALOG, "client_id": a.get("client_id") if cat.get("auth") == "oauth_client" else None,
            "connected_at": a.get("connected_at"), "error": a.get("error"),
            "icon": icon_host(cat.get("site") or a.get("url") or cat.get("url") or "")}


def icon_host(url: str) -> str:
    """The host whose site icon stands for an app (the sidecar's /favicon fetches it server-side)."""
    return (urllib.parse.urlsplit(url).hostname or "").lower()


def listing() -> dict:
    with _lock:
        reg = _load()
    ids = list(CATALOG) + [i for i in reg.get("apps", {}) if i not in CATALOG]
    apps = [_app_entry(i, reg) for i in ids]
    # one Google client serves every Google app: offer the one already entered
    gid = next((a["client_id"] for a in apps if a["group"] == "google" and a["client_id"]), None)
    return {"apps": apps, "google_client_id": gid}


# --------------------------------------------------------------------------- connect

def _clean_origin(origin: str) -> str:
    p = urllib.parse.urlsplit(str(origin or ""))
    if p.scheme not in ("https", "http") or not p.netloc or p.path not in ("", "/") or p.query or p.fragment:
        raise AppError("bad page address")
    if p.scheme == "http" and p.hostname not in ("localhost", "127.0.0.1"):
        raise AppError("sign-in needs the https address (or localhost on this Mac)")
    return f"{p.scheme}://{p.netloc}"


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def start(body: dict) -> dict:
    """Begin a sign-in. body: id, origin (location.origin), [client_id, client_secret] for oauth_client,
    or for a custom app: name, url, auth. Returns {authorize_url} (open it) or {ok} for token apps."""
    app_id = str(body.get("id") or "").strip().lower()
    if (CATALOG.get(app_id) or {}).get("auth") == "unavailable":
        raise AppError(CATALOG[app_id].get("note") or "this app can't be connected yet")
    with _lock:
        reg = _load()
        apps = reg.setdefault("apps", {})
        if app_id not in CATALOG and not (app_id in apps and apps[app_id].get("url")):
            app_id = _add_custom(apps, body)
        cat = CATALOG.get(app_id) or {}
        a = apps.setdefault(app_id, {})
        url, auth = a.get("url") or cat["url"], a.get("auth") or cat["auth"]
        a.update({"url": url, "auth": auth, "name": a.get("name") or cat.get("name") or app_id})
        _save(reg)
    if auth == "token":
        return set_token(app_id, str(body.get("token") or ""))
    if auth == "none":
        _mark(app_id, connected=True)
        return {"ok": True, "id": app_id}
    redirect = _clean_origin(body.get("origin")) + RETURN_PATH
    meta = discover(url)
    client_id = str(body.get("client_id") or "").strip()
    client_secret = str(body.get("client_secret") or "").strip()
    if auth == "oauth_client":
        if not client_id:
            with _lock:
                reg = _load()
            client_id = next((x.get("client_id") for k, x in reg.get("apps", {}).items()
                              if x.get("client_id") and (k == app_id or (cat.get("group") and CATALOG.get(k, {}).get("group") == cat.get("group")))), "")
            if client_id and not client_secret:
                client_secret = _shared_secret(app_id, reg)
        if not client_id:
            raise AppError("paste the client ID first")
    elif not client_id:
        if not meta.get("registration_endpoint"):
            raise AppError("this server needs its own client ID: add it as a custom app with one")
        code, js, _h = _http(meta["registration_endpoint"], data={
            "client_name": "Tabbie", "redirect_uris": [redirect], "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"], "token_endpoint_auth_method": "none"})
        if code not in (200, 201) or not js.get("client_id"):
            raise AppError(f"{urllib.parse.urlsplit(url).netloc} didn't let Tabbie register (HTTP {code})")
        client_id, client_secret = js["client_id"], js.get("client_secret") or ""
    verifier = _b64(pysecrets.token_bytes(32))
    state = STATE_PREFIX + _b64(pysecrets.token_bytes(18))
    q = {"response_type": "code", "client_id": client_id, "redirect_uri": redirect, "state": state,
         "code_challenge": _b64(hashlib.sha256(verifier.encode()).digest()), "code_challenge_method": "S256"}
    if meta["scopes"]:
        q["scope"] = " ".join(meta["scopes"])
    if _is_google(meta["authorization_endpoint"]):
        q.update({"access_type": "offline", "prompt": "consent", "include_granted_scopes": "true"})
    else:
        q["resource"] = meta["resource"]
    with _lock:
        reg = _load()
        now = time.time()
        pend = {k: v for k, v in (reg.get("pending") or {}).items() if now - v.get("ts", 0) < PENDING_TTL}
        pend[state] = {"id": app_id, "verifier": verifier, "redirect_uri": redirect, "ts": now}
        reg["pending"] = pend
        a = reg["apps"][app_id]
        a.update({"client_id": client_id, "token_endpoint": meta["token_endpoint"], "resource": meta["resource"],
                  "google": _is_google(meta["authorization_endpoint"])})
        _save(reg)
    if client_secret:
        blob = _store_get(app_id)
        blob["client_secret"] = client_secret
        _store_set(app_id, blob)
    sep = "&" if "?" in meta["authorization_endpoint"] else "?"
    return {"ok": True, "id": app_id, "authorize_url": meta["authorization_endpoint"] + sep + urllib.parse.urlencode(q)}


def _shared_secret(app_id: str, reg: dict) -> str:
    group = CATALOG.get(app_id, {}).get("group")
    for k in reg.get("apps", {}):
        if k != app_id and group and CATALOG.get(k, {}).get("group") == group:
            s = _store_get(k).get("client_secret")
            if s:
                return s
    return ""


def name_from_url(url: str) -> str:
    """https://admin.gaffswipe.co.uk/api/mcp -> Gaffswipe."""
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    parts = [x for x in host.split(".") if x not in ("www", "mcp", "api", "admin", "app")]
    while len(parts) > 1 and parts[-1] in ("com", "co", "uk", "io", "ai", "net", "org", "app", "dev", "so", "au", "de"):
        parts.pop()
    return (parts[-1] if parts else host or "App").replace("-", " ").title()[:40]


def detect_auth(url: str) -> str:
    """auto: oauth when the server lets any app register, oauth_client when it publishes a sign-in but no
    registration, token when it wants a key, none when it answers without one."""
    try:
        meta = discover(url)
        return "oauth" if meta.get("registration_endpoint") else "oauth_client"
    except AppError:
        pass
    try:
        code, _js, _h = _http(url, data={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "Tabbie", "version": "1"}}},
            headers={"Accept": "application/json, text/event-stream"})
    except AppError:
        raise AppError("couldn't reach that address") from None
    return "token" if code in (401, 403) else "none"


def _add_custom(apps: dict, body: dict) -> str:
    url = str(body.get("url") or "").strip()
    p = urllib.parse.urlsplit(url)
    if p.scheme != "https" or not p.netloc or p.username or p.password:
        raise AppError("paste the app's https link (like https://example.com/mcp)")
    name = str(body.get("name") or "").strip()[:40] or name_from_url(url)
    auth = str(body.get("auth") or "auto")
    if auth == "auto":
        auth = detect_auth(url)
        if auth == "token" and not body.get("token"):
            raise AppError("this app wants a token or API key: pick “A token or API key” and paste it")
        if auth == "oauth_client" and not body.get("client_id"):
            raise AppError("this app needs its own client ID: pick “My client ID” and paste it")
    if auth not in ("oauth", "oauth_client", "token", "none"):
        raise AppError("bad sign-in type")
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:24] or "app"
    app_id = base if ID_RX.match(base) else "app-" + base
    app_id = app_id[:32]
    if not ID_RX.match(app_id):
        app_id = "app-" + _b64(pysecrets.token_bytes(4)).lower().replace("_", "x").replace("-", "x")
    i = 2
    while app_id in CATALOG or (app_id in apps and apps[app_id].get("url") != url):
        app_id = f"{base[:28]}-{i}"
        i += 1
    apps.setdefault(app_id, {}).update({"name": name, "url": url, "auth": auth})
    return app_id


def callback(body: dict) -> dict:
    state, code = str(body.get("state") or ""), str(body.get("code") or "")
    err = str(body.get("error") or "")
    with _lock:
        reg = _load()
        pend = (reg.get("pending") or {}).pop(state, None)
        _save(reg)
    if not pend or time.time() - pend.get("ts", 0) > PENDING_TTL:
        raise AppError("that sign-in expired: try Connect again")
    app_id = pend["id"]
    if err or not code:
        _mark(app_id, error="sign-in was cancelled" if err == "access_denied" else "sign-in failed")
        raise AppError("sign-in was cancelled" if err == "access_denied" else "sign-in failed")
    a = (reg.get("apps") or {}).get(app_id) or {}
    blob = _store_get(app_id)
    form = {"grant_type": "authorization_code", "code": code, "redirect_uri": pend["redirect_uri"],
            "client_id": a.get("client_id", ""), "code_verifier": pend["verifier"]}
    if blob.get("client_secret"):
        form["client_secret"] = blob["client_secret"]
    if a.get("resource") and not a.get("google"):
        form["resource"] = a["resource"]
    st, js, _h = _http(a.get("token_endpoint", ""), form=form)
    if st != 200 or not js.get("access_token"):
        _mark(app_id, error="the service refused the sign-in")
        raise AppError(f"the service refused the sign-in (HTTP {st})")
    _save_tokens(app_id, blob, js)
    _mark(app_id, connected=True)
    return {"ok": True, "id": app_id, "name": _app_entry(app_id, _load())["name"]}


def _save_tokens(app_id: str, blob: dict, js: dict) -> None:
    blob = dict(blob)
    blob["access_token"] = js["access_token"]
    if js.get("refresh_token"):
        blob["refresh_token"] = js["refresh_token"]
    exp = js.get("expires_in")
    blob["expires_at"] = int(time.time() + int(exp)) if isinstance(exp, (int, float, str)) and str(exp).isdigit() else None
    _store_set(app_id, blob)


def _mark(app_id: str, *, connected: bool | None = None, error: str | None = None) -> None:
    with _lock:
        reg = _load()
        a = reg.setdefault("apps", {}).setdefault(app_id, {})
        if connected is not None:
            a["connected"] = connected
            if connected:
                a["connected_at"] = int(time.time())
                a.setdefault("enabled", True)
        a["error"] = error
        _save(reg)


def set_token(app_id: str, token: str) -> dict:
    token = token.strip()
    if not token or len(token) > 4000 or any(c in token for c in "\r\n "):
        raise AppError("that doesn't look like a token")
    with _lock:
        reg = _load()
        if app_id not in reg.get("apps", {}) and app_id not in CATALOG:
            raise AppError("unknown app")
        a = reg.setdefault("apps", {}).setdefault(app_id, {})
        cat = CATALOG.get(app_id) or {}
        a.update({"auth": "token", "url": a.get("url") or cat.get("url"), "name": a.get("name") or cat.get("name") or app_id})
        _save(reg)
    _store_set(app_id, {"access_token": token, "expires_at": None})
    _mark(app_id, connected=True)
    return {"ok": True, "id": app_id}


def disconnect(body: dict) -> dict:
    app_id = str(body.get("id") or "")
    _probe_cache.pop(app_id, None)
    _store_del(app_id)
    with _lock:
        reg = _load()
        apps = reg.setdefault("apps", {})
        if app_id in CATALOG:
            keep = {k: v for k, v in (apps.get(app_id) or {}).items() if k == "client_id"}
            apps[app_id] = keep
        else:
            apps.pop(app_id, None)
        _save(reg)
    return {"ok": True}


def toggle(body: dict) -> dict:
    app_id = str(body.get("id") or "")
    with _lock:
        reg = _load()
        a = reg.get("apps", {}).get(app_id)
        if not a or not a.get("connected"):
            raise AppError("connect it first")
        a["enabled"] = bool(body.get("enabled"))
        _save(reg)
    return {"ok": True}


# --------------------------------------------------------------------------- tokens for workers

def _needs_refresh(blob: dict, failed: str | None) -> bool:
    if not blob.get("access_token") or not blob.get("refresh_token"):
        return False
    if failed and blob["access_token"] == failed:  # the app turned this exact token down: renew it now
        return True
    exp = blob.get("expires_at")
    return bool(exp) and exp - time.time() <= REFRESH_EARLY


def access_token(app_id: str, failed: str | None = None) -> str | None:
    """A usable access token, refreshed first when it's about to expire (one refresh at a time, across
    processes). failed: a token the app just refused (401): refresh now unless someone already has."""
    blob = _store_get(app_id)
    if not blob.get("access_token"):
        return None
    if not _needs_refresh(blob, failed):
        return blob["access_token"]
    with _refresh_lock, _file_lock():
        blob = _store_get(app_id)  # another process may have refreshed while we waited
        if not _needs_refresh(blob, failed):
            return blob.get("access_token")
        exp = blob.get("expires_at")
        a = _load().get("apps", {}).get(app_id) or {}
        form = {"grant_type": "refresh_token", "refresh_token": blob["refresh_token"], "client_id": a.get("client_id", "")}
        if blob.get("client_secret"):
            form["client_secret"] = blob["client_secret"]
        if a.get("resource") and not a.get("google"):
            form["resource"] = a["resource"]
        try:
            st, js, _h = _http(a.get("token_endpoint", ""), form=form)
        except AppError:
            return blob["access_token"] if exp and exp > time.time() else None
        if st != 200 or not js.get("access_token"):
            if st in (400, 401):
                _mark(app_id, connected=False, error="signed out: connect it again")
            return None
        _save_tokens(app_id, blob, js)
        return js["access_token"]


# --------------------------------------------------------------------------- local proxy (mcp_proxy.py)
# Workers don't get the app's own token: they talk to Tabbie's proxy on 127.0.0.1, which adds the current
# token to every request. Some apps (Jazz) kill the old access token the moment it is refreshed, so a token
# handed to one run went dead as soon as another run (Claude or GPT) refreshed it, and any run longer than
# the token's life (Jazz: 1 h) lost the app and asked to sign in again. The proxy refreshes on expiry and on
# a 401, in one place, so every running session keeps working.

PROXY_HOST = "127.0.0.1"
PROXY_PORT = int(os.environ.get("TABBIE_MCP_PROXY_PORT") or 8795)
PROXY_KEY_FILE = STATE_DIR / "mcp-proxy.key"
RUN_KEY_TTL = 7 * 86400
_proxy_seen: dict = {"at": 0.0, "up": False}


def _proxy_secret() -> bytes:
    try:
        k = PROXY_KEY_FILE.read_text(encoding="utf-8").strip()
        if len(k) >= 32:
            return k.encode()
    except OSError:
        pass
    k = pysecrets.token_urlsafe(32)
    PROXY_KEY_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = PROXY_KEY_FILE.with_name(PROXY_KEY_FILE.name + f".{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(k)
    try:
        os.link(tmp, PROXY_KEY_FILE)  # first writer wins; a racing one reads theirs
    except OSError:
        pass
    tmp.unlink(missing_ok=True)
    return PROXY_KEY_FILE.read_text(encoding="utf-8").strip().encode()


def run_key(app_id: str, ttl: int = RUN_KEY_TTL) -> str:
    """What a worker sends the proxy for one app: tpx1.<expiry>.<hmac>. Not the app's token."""
    exp = int(time.time()) + ttl
    import hmac as _hmac
    sig = _b64(_hmac.new(_proxy_secret(), f"{app_id}.{exp}".encode(), hashlib.sha256).digest())
    return f"tpx1.{exp}.{sig}"


def check_run_key(app_id: str, key: str) -> bool:
    import hmac as _hmac
    try:
        tag, exp, sig = str(key or "").split(".", 2)
        if tag != "tpx1" or int(exp) < time.time():
            return False
        want = _b64(_hmac.new(_proxy_secret(), f"{app_id}.{int(exp)}".encode(), hashlib.sha256).digest())
        return _hmac.compare_digest(want.encode(), sig.encode())
    except (ValueError, OSError):
        return False


def proxy_base() -> str | None:
    """The proxy's address when it is answering (checked at most every 10 s), else None: workers then get
    the token directly, as before. TABBIE_MCP_PROXY=off turns the proxy off."""
    if os.environ.get("TABBIE_MCP_PROXY") == "off":
        return None
    now = time.time()
    if now - _proxy_seen["at"] > 10:
        up = False
        try:
            with urllib.request.urlopen(f"http://{PROXY_HOST}:{PROXY_PORT}/health", timeout=0.5) as r:
                up = json.loads(r.read(4096) or b"{}").get("service") == "tabbie-mcp-proxy"
        except (OSError, ValueError, urllib.error.URLError):
            up = False
        _proxy_seen.update(at=now, up=up)
    return f"http://{PROXY_HOST}:{PROXY_PORT}" if _proxy_seen["up"] else None


class _file_lock:
    """Cross-process lock (sidecar + router workers) around a refresh."""
    def __enter__(self):
        self.fh = None
        try:
            import fcntl
            REGISTRY.parent.mkdir(parents=True, exist_ok=True)
            self.fh = open(REGISTRY.parent / "mcp-apps.lock", "w")
            fcntl.flock(self.fh, fcntl.LOCK_EX)
        except (ImportError, OSError):
            pass
        return self

    def __exit__(self, *exc):
        if self.fh:
            self.fh.close()


# --------------------------------------------------------------------------- live check: connect + list tools

PROBE_TTL = 300
PROBE_FAIL_TTL = 15   # a failed check is re-tried soon: a blip (wake, network) mustn't read as "can't reach" for minutes
_probe_cache: dict[str, dict] = {}


def _rpc(url: str, method: str, params: dict | None, headers: dict, rid: int | None) -> tuple[int, dict, dict]:
    """One MCP JSON-RPC POST (streamable HTTP): the answer comes as JSON or as an SSE stream."""
    msg = {"jsonrpc": "2.0", "method": method, **({"params": params} if params is not None else {})}
    if rid is not None:
        msg["id"] = rid
    h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
         "User-Agent": "Tabbie-MCP/1", "MCP-Protocol-Version": "2025-06-18", **headers}
    req = urllib.request.Request(url, data=json.dumps(msg).encode(), headers=h, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as r:
            code, hdrs, ctype = r.status, dict(r.headers), r.headers.get("Content-Type", "")
            raw = r.read(2_000_000).decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, {}, dict(e.headers or {})
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise AppError(f"couldn't reach {urllib.parse.urlsplit(url).netloc}") from e
    if rid is None or not raw.strip():
        return code, {}, hdrs
    if "text/event-stream" in ctype:
        for block in raw.split("\n\n"):
            data = "\n".join(ln[5:].lstrip() for ln in block.splitlines() if ln.startswith("data:"))
            try:
                js = json.loads(data) if data else None
            except json.JSONDecodeError:
                continue
            if isinstance(js, dict) and js.get("id") == rid:
                return code, js, hdrs
        return code, {}, hdrs
    try:
        js = json.loads(raw)
    except json.JSONDecodeError:
        js = {}
    return code, js if isinstance(js, dict) else {}, hdrs


def probe(app_id: str, force: bool = False) -> dict:
    """Connect to a connected app the way a worker will and list its tools: {ok, tools:[{name, description}]}
    or {ok: False, error}. Cached a few minutes; force re-checks (just connected, or Check again)."""
    hit = _probe_cache.get(app_id)
    if hit and not force and time.time() - hit["at"] < (PROBE_TTL if hit.get("ok") else PROBE_FAIL_TTL):
        return hit
    out = _probe_once(app_id)
    if not out.get("ok") and out.get("transient"):
        time.sleep(1.0)   # one quiet second try: a dropped connection usually answers straight after
        out = _probe_once(app_id)
    out.pop("transient", None)
    if out.get("cache", True):
        _probe_cache[app_id] = out
    out.pop("cache", None)
    return out


def _probe_once(app_id: str) -> dict:
    a = (_load().get("apps") or {}).get(app_id) or {}
    if not (a.get("connected") and a.get("url")):
        return {"ok": False, "error": "not connected", "at": time.time(), "cache": False}
    headers: dict = {}
    if a.get("auth") != "none":
        tok = access_token(app_id)
        if not tok:
            return {"ok": False, "error": "signed out: connect it again", "at": time.time()}
        headers["Authorization"] = "Bearer " + tok
    try:
        code, js, hdrs = _rpc(a["url"], "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                                       "clientInfo": {"name": "Tabbie", "version": "1"}}, headers, 1)
        if code in (401, 403):
            raise AppError("the app turned the sign-in down: connect it again")
        if code >= 400 or "result" not in js:
            raise AppError(f"the app didn't answer like an MCP server (HTTP {code})")
        sid = hdrs.get("Mcp-Session-Id") or hdrs.get("mcp-session-id")
        if sid:
            headers["Mcp-Session-Id"] = sid
        _rpc(a["url"], "notifications/initialized", None, headers, None)
        tools, cursor = [], None
        for i in range(5):
            code, js, _h = _rpc(a["url"], "tools/list", {"cursor": cursor} if cursor else {}, headers, 2 + i)
            res = js.get("result") or {}
            tools += [{"name": str(t.get("name") or ""), "description": str(t.get("description") or "")[:200]}
                      for t in res.get("tools") or [] if isinstance(t, dict)]
            cursor = res.get("nextCursor")
            if not cursor:
                break
        out = {"ok": True, "tools": tools, "at": time.time()}
    except AppError as exc:
        out = {"ok": False, "error": str(exc), "at": time.time(),
               "transient": str(exc).startswith("couldn't reach")}
    return out


def _codex_common(key: str) -> list[str]:
    """codex exec runs with no one to answer approval prompts, so a connected app's tools are pre-approved
    (the user approved the app by connecting it; Claude Code's worker runs in auto mode the same way)."""
    return ["-c", f"mcp_servers.{key}.startup_timeout_sec=20",
            "-c", f'mcp_servers.{key}.default_tools_approval_mode="approve"']


def worker_mcp() -> dict:
    """What a worker run gets: {"env": {TABBIE_APP_X: token}, "claude": {id: server}, "codex": [-c args],
    "codex_wait": [-c args]}. codex_wait marks the apps required, so Codex waits for them to start instead of
    leaving a slow one out of the turn (it would quietly drop it); see providers.codex_app_args.
    Only enabled, connected apps with a usable token. Never raises."""
    out: dict = {"env": {}, "claude": {}, "codex": [], "codex_wait": [], "apps": []}
    try:
        reg = _load()
    except Exception:
        return out
    proxy, probed = None, False
    for app_id, a in sorted((reg.get("apps") or {}).items()):
        if not (a.get("connected") and a.get("enabled", True) and a.get("url")) or not ID_RX.match(app_id):
            continue
        if not probed:  # only probe the proxy when an app needs it (a closed port is slow to fail on Windows)
            probed = True
            try:
                proxy = proxy_base()
            except Exception:
                proxy = None
        url = a["url"]
        try:
            if proxy and a.get("auth") != "none":
                # the proxy adds the live token per request; the run only gets a key for the proxy
                tok = run_key(app_id) if _store_get(app_id).get("access_token") else None
                url = f"{proxy}/mcp/{app_id}"
            else:
                tok = access_token(app_id)
        except Exception as exc:
            sys.stderr.write(f"mcp_apps: {app_id} token: {type(exc).__name__}\n")
            tok = None
        key = app_id.replace("-", "_")
        name = a.get("name") or (CATALOG.get(app_id) or {}).get("name") or app_id
        if a.get("auth") == "none":  # an open server: no sign-in, no header
            out["apps"].append({"id": app_id, "name": name})
            out["claude"][app_id] = {"type": "http", "url": a["url"]}
            out["codex"] += ["-c", f"mcp_servers.{key}.url={json.dumps(a['url'])}", *_codex_common(key)]
            out["codex_wait"] += ["-c", f"mcp_servers.{key}.required=true"]
            continue
        if not tok:
            continue
        out["apps"].append({"id": app_id, "name": name})
        env = env_name(app_id)
        out["env"][env] = tok
        out["claude"][app_id] = {"type": "http", "url": url, "headers": {"Authorization": "Bearer ${" + env + "}"}}
        out["codex"] += ["-c", f"mcp_servers.{key}.url={json.dumps(url)}",
                         "-c", f"mcp_servers.{key}.bearer_token_env_var={json.dumps(env)}", *_codex_common(key)]
        out["codex_wait"] += ["-c", f"mcp_servers.{key}.required=true"]
    return out


# --------------------------------------------------------------------------- telling the worker about them
def _said(text: str, name: str, app_id: str) -> bool:
    """@Notion / @notion / "use Notion" / "use the gaffswipe mcp" in the user's message."""
    names = {name.lower(), app_id.lower(), app_id.replace("-", " ").lower()}
    for n in names:
        e = re.escape(n)
        if re.search(rf"(?<![\w@])@{e}(?![\w-])", text, re.I):
            return True
        if re.search(rf"\buse\s+(?:the\s+|my\s+|our\s+)?{e}\b", text, re.I):
            return True
    return False


def prompt_note(prompt: str, apps: list[dict]) -> str:
    """The request plus a short note about Tabbie's apps: which are connected (use them whenever they help,
    unasked), which the user tagged (@Notion: use it), and tagged ones that aren't connected (say so).
    Appended to the task, not the system rules, so the rules stay byte-identical and cached."""
    text = str(prompt or "")
    lines = []
    if apps:
        listed = ", ".join(f"{a['name']} (MCP server `{a['id']}`, tools `mcp__{a['id']}__*`)" for a in apps)
        lines.append(f"[Tabbie apps connected for this chat: {listed}. They are live connections to those services: "
                     "use their tools whenever they would help, without waiting to be asked, and prefer them over "
                     "reading code, files or memory for anything about the service's current data. If their tools "
                     "aren't loaded yet, load them first (ToolSearch with the app's name).]")
        for a in apps:
            if _said(text, a["name"], a["id"]):
                lines.append(f"[The user asked for {a['name']}: answer this with the `{a['id']}` MCP server's tools "
                             f"(`mcp__{a['id']}__*`), not by searching code or files.]")
    have = {a["id"] for a in apps}
    try:
        reg = (_load().get("apps") or {})
    except Exception:
        reg = {}
    for app_id, cat in list(CATALOG.items()) + [(k, v) for k, v in reg.items() if k not in CATALOG]:
        if app_id in have:
            continue
        name = (reg.get(app_id) or {}).get("name") or cat.get("name") or app_id
        if re.search(rf"(?<![\w@])@{re.escape(name)}(?![\w-])|(?<![\w@])@{re.escape(app_id)}(?![\w-])", text, re.I):
            lines.append(f"[The user tagged @{name}, but it isn't connected (or is switched off) in Tabbie: say so "
                         "briefly and point them to Connections in the sidebar.]")
    return text + ("\n\n" + "\n".join(lines) if lines else "")
