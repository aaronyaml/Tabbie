#!/usr/bin/env python3
"""Tabbie setup page: the same steps as bin/setup-terminal, as a page in your browser.

bin/setup starts this on 127.0.0.1 (a random free port) and opens the page with a one-time token.
Only this computer can reach it: it binds to loopback, checks the Host header (no DNS rebinding), and
every request needs the token cookie; POSTs also need a same-origin Origin and an X-Tabbie header.
Every action is from a fixed list (no command ever comes from the page), and installs/sign-ins run
the providers' own official commands. Stdlib only: runs on the computer's built-in Python 3.9.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import shlex
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parents[1]
HOME = Path.home()
TOKEN = secrets.token_urlsafe(24)
PAGE = Path(__file__).with_name("page.html")
BRAND = {"tabbie.png": ROOT / "brand" / "avatar" / "current.png",
         "favicon.svg": ROOT / "brand" / "icons" / "favicon.svg"}
ENV_FILE = ROOT / "hermes-webui" / ".env"
CADDY_CA = HOME / "Library/Application Support/Caddy/pki/authorities/local/root.crt"
TS_APP = "/Applications/Tailscale.app/Contents/MacOS/Tailscale"
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
os.environ["PATH"] = os.pathsep.join([str(HOME / ".hermes/bin"), str(HOME / ".local/bin"), "/opt/homebrew/bin",
                                      "/usr/local/bin", os.environ.get("PATH", "")])
sys.path.insert(0, str(ROOT))
from hmem import agents as agent_set  # noqa: E402
from hmem import motion as motion_studio  # noqa: E402
from hmem import setup_news  # noqa: E402
from hmem import ports  # noqa: E402  (free ports for the secure address etc.; names an app that blocks one)  (steps added since install: the WebUI offers them unless seen here)
import types as _types  # noqa: E402
_pkg = _types.ModuleType("cc_sidecar_pkg"); _pkg.__path__ = [str(ROOT / "plugin" / "command-centre")]
sys.modules.setdefault("cc_sidecar_pkg", _pkg)
import importlib as _il  # noqa: E402
vault = _il.import_module("cc_sidecar_pkg.secrets")  # Tabbie's 1Password secrets (names only; never a value)

# Tools install with bin/install-tool: official sources, the right build for Apple silicon or Intel,
# into ~/.local/bin. No Homebrew and no Mac password. Only Apple's developer tools (git, python3)
# come from Apple's own installer window.
TOOLS = ("hermes", "claude", "codex", "caddy", "uv", "node")
HUB_MODEL = {"openai-codex": "gpt-6.1-sol", "anthropic": "claude-sonnet-5-5"}


def have(cmd: str) -> bool:
    return shutil.which(cmd) is not None


def sh(cmd: list, timeout: int = 20) -> tuple:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, stdin=subprocess.DEVNULL)
        return r.returncode, (r.stdout or "") + (r.stderr or "")
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, str(exc)


def tailscale() -> list:
    for c in ("tailscale", TS_APP):
        if have(c) or os.access(c, os.X_OK):
            sock = ROOT / "state" / "tailscale" / "tailscaled.sock"
            return [c, "--socket", str(sock)] if sock.exists() else [c]
    return []


# ── state ────────────────────────────────────────────────────────────────────────────────────────
def https_check(url: str, ca: Path = CADDY_CA, timeout: float = 5.0) -> dict:
    """Does Tabbie's secure address really work, the way a browser on this Mac sees it? Resolves the name,
    checks the certificate against Caddy's local CA (and the name on it), and expects the WebUI's login
    page. Setup said "All done" while this failed (TB-HO-9); a trusted CA alone doesn't prove it."""
    import ssl
    import urllib.error
    import urllib.request
    if not url.startswith("https://"):
        return {"ok": False, "error": "no secure address yet"}
    try:
        ctx = ssl.create_default_context(cafile=str(ca)) if ca.exists() else ssl.create_default_context()
    except (OSError, ssl.SSLError):
        ctx = ssl.create_default_context()
    host = urlsplit(url).hostname or url
    req = urllib.request.Request(url.rstrip("/") + "/login", headers={"User-Agent": "tabbie-setup"})
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
            code = r.status
    except urllib.error.HTTPError as e:
        code = e.code
    except urllib.error.URLError as e:
        why = e.reason
        if isinstance(why, ssl.SSLCertVerificationError) or isinstance(why, ssl.SSLError):
            return {"ok": False, "error": f"{host}'s certificate isn't trusted yet"}
        if isinstance(why, OSError) and getattr(why, "errno", None) in (8, -2, -3, -5):  # name not found
            return {"ok": False, "error": f"this Mac can't find {host} yet"}
        return {"ok": False, "error": f"{host} doesn't answer yet"}
    except (OSError, ValueError):
        return {"ok": False, "error": f"{host} doesn't answer yet"}
    if code >= 500:
        return {"ok": False, "error": f"the secure address answers, but Tabbie behind it doesn't (HTTP {code})"}
    return {"ok": True, "error": ""}


def _name():
    try:
        m = re.search(r'^\s*name:\s*"(.*)",\s*$', (ROOT / "webui-extension" / "local.js").read_text(), re.M)
        return json.loads(f'"{m.group(1)}"') if m else ""
    except (OSError, ValueError):
        return None


def state() -> dict:
    chosen = agent_set.path().exists()
    on = agent_set.enabled()
    hub = sh(["hermes", "config", "get", "model.provider"])[1].strip().splitlines()[-1:] if have("hermes") else []
    hub = hub[0].strip() if hub else ""
    checks = {
        "claude_in": lambda: have("claude") and "claude.ai" in sh(["claude", "auth", "status"])[1],
        "codex_in": lambda: have("codex") and "ChatGPT" in sh(["codex", "login", "status"])[1],
        "hub_in": lambda: have("hermes") and bool(hub) and re.search(
            rf"^{re.escape(hub)} .*\n(?:\s+.*\n)*?\s+#\d+\s+\S+\s+oauth", sh(["hermes", "auth", "list"])[1] + "\n", re.M) is not None,
        # every service in services/ (an update can add one, e.g. the cc-sidecar), not just the WebUI
        # installed AND running: a service that keeps crashing (say, its port is taken) isn't "running"
        "services": lambda: all(_running(t.name[: -len(".plist.template")])
                                for t in (ROOT / "services").glob("*.plist.template")),
        "ports": lambda: ports.pick(save=False),
        "trusted": lambda: CADDY_CA.exists() and sh(["security", "verify-cert", "-q", "-p", "ssl", "-c", str(CADDY_CA)])[0] == 0,  # trusted for SSL is how caddy trust adds it; the default (basic) policy says not trusted
        "https": lambda: https_check(ports.url()),
        "git": lambda: sh(["xcode-select", "-p"])[0] == 0 and have("git"),
        # Linked isn't enough: Hermes loads a user plugin only once it's enabled.
        "plugins": lambda: have("hermes") and all(f"- {p}" in sh(["hermes", "config", "get", "plugins.enabled"])[1]
                                                  for p in ("command-centre", "fragment-memory", "limits", "workboard")),
    }
    ts = tailscale()
    if ts:
        checks["ts_on"] = lambda: sh(ts + ["status"])[0] == 0
        checks["ts_served"] = lambda: any(f"127.0.0.1:{p}" in sh(ts + ["serve", "status"])[1]
                                          for p in (ports.saved()["tailscale"], 8787))
    with ThreadPoolExecutor(max_workers=len(checks)) as ex:
        futs = {k: ex.submit(fn) for k, fn in checks.items()}
        got = {k: f.result() if k in ("ports", "https") else bool(f.result()) for k, f in futs.items()}
    pr = got.pop("ports")
    https = got.pop("https")
    ts_url = ""
    if got.get("ts_on"):
        try:
            ts_url = "https://" + json.loads(sh(ts + ["status", "--json"])[1])["Self"]["DNSName"].rstrip(".")
        except (ValueError, KeyError):
            pass
    env = ENV_FILE.read_text() if ENV_FILE.exists() else ""
    files = all([(ROOT / "webui-extension/local.js").exists(), (ROOT / "config/projects.yaml").exists(), ENV_FILE.exists(),
                 (HOME / ".hermes/plugins/command-centre").exists(), (ROOT / "memory").exists(), got["plugins"]])
    tools = {"git": got["git"], "hermes": have("hermes"), "claude": have("claude"), "codex": have("codex"),
             "caddy": have("caddy"), "uv": have("uv")}
    return {
        "name": _name(), "agents": on if chosen else None, "hub": hub,
        "tools": tools,
        "signin": {"hub": got["hub_in"], "claude": got["claude_in"], "codex": got["codex_in"]},
        "files": files,
        "password": bool(re.search(r"^HERMES_WEBUI_PASSWORD=.+", env, re.M)),
        "services": got["services"],
        "cert": {"caddy": have("caddy"), "exists": CADDY_CA.exists(), "trusted": got["trusted"]},
        # the address really works in a browser here: trusted certificate, right name, Tabbie answering
        "https": https,
        "tailscale": {"installed": bool(ts), "connected": got.get("ts_on", False), "served": got.get("ts_served", False),
                      "url": ts_url},
        "open_url": ports.url(),
        "http_url": ports.url(scheme="http"),
        # roles with no free port, and the apps holding them (the page offers to quit each one)
        "ports": {"blocked": [dict(b, text=ports.describe(b)) for b in pr["blocked"] + pr["fixed"]],
                  "moved": pr["moved"], "url": pr["url"]},
        "motion": _motion(),
        "onepassword": _onepassword(),
    }


_OP_CACHE: dict = {}


def _running(label: str) -> bool:
    """Loaded, and either running now or (a scheduled one, like the Dreamer) its last run ended fine."""
    rc, out = sh(["launchctl", "list", label])
    return rc == 0 and ('"PID" =' in out or re.search(r'"LastExitStatus" = 0;', out) is not None)


def _onepassword() -> dict:
    """The 1Password step (optional): CLI installed, desktop app linked (CLI integration), vault, service
    account token in the Keychain and working. Booleans only. Cached 20 s (each check asks 1Password)."""
    hit = _OP_CACHE.get("v")
    if hit and time.time() - hit[0] < 20:
        return hit[1]
    op = have("op")
    out = {"op": op, "linked": False, "vault": vault.VAULT, "token": bool(vault._token()), "connected": False}
    if op:
        rc, txt = sh(["op", "account", "list"], timeout=10)
        out["linked"] = rc == 0 and bool(txt.strip())
        if out["token"]:
            try:
                vault.items()
                out["connected"] = True
            except vault.SecretError:
                pass
    _OP_CACHE["v"] = (time.time(), out)
    return out


def _motion() -> dict:
    """The Motion studio (optional step): Node, the studio folder and its packages. No keys, only booleans."""
    p = motion_studio.studio_dir()
    node = have("node")
    return {"path": str(p), "node": node, "exists": p.is_dir(), "deps": motion_studio.deps_ready(p),
            "ready": node and p.is_dir() and motion_studio.deps_ready(p)}


# ── jobs ─────────────────────────────────────────────────────────────────────────────────────────
JOBS: dict = {}
_LOCK = threading.Lock()


def job(cmd, label: str) -> str:
    """Run a fixed command in the background; the page polls its output."""
    jid = secrets.token_hex(6)
    j = {"label": label, "lines": [], "done": False, "ok": None, "started": time.time()}
    JOBS[jid] = j

    def run():
        try:
            p = subprocess.Popen(cmd, cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                 stdin=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace", bufsize=1,
                                 env={**os.environ, "NONINTERACTIVE": "1", "CI": "", "TERM": "dumb"})
            for line in p.stdout:
                line = ANSI.sub("", line.rstrip("\n")).replace("\r", "")
                if line.strip():
                    with _LOCK:
                        j["lines"] = (j["lines"] + [line[:400]])[-300:]
            j["ok"] = p.wait() == 0
        except OSError as exc:
            j["lines"].append(str(exc)); j["ok"] = False
        j["done"] = True
    threading.Thread(target=run, daemon=True).start()
    return jid


def in_terminal(command: str) -> dict:
    """For steps that need your computer password or typing: open Terminal with the command ready."""
    script = f"cd {shlex.quote(str(ROOT))} && {command}"
    esc = script.replace("\\", "\\\\").replace('"', '\\"')
    sh(["osascript", "-e", f'tell application "Terminal" to do script "{esc}"', "-e", 'tell application "Terminal" to activate'])
    return {"ok": True, "terminal": True}


def write_name(name: str) -> None:
    name = " ".join(str(name or "").split())[:40]
    js = ("// Per-machine settings (git-ignored). Regenerate with bin/setup.\nwindow.HX_LOCAL = {\n"
          f"  home: {json.dumps(str(HOME))},\n  hermes: {json.dumps(str(ROOT))},\n"
          f"  motion: {json.dumps(str(motion_studio.studio_dir()))},\n  name: {json.dumps(name, ensure_ascii=False)},\n}};\n")
    (ROOT / "webui-extension" / "local.js").write_text(js)


def write_password(pw: str) -> None:
    if not ENV_FILE.exists():
        raise ValueError("Run step 5 (Local files) first")
    lines = [l for l in ENV_FILE.read_text().splitlines() if not l.startswith("HERMES_WEBUI_PASSWORD=")]
    lines.append("HERMES_WEBUI_PASSWORD=" + pw)
    tmp = ENV_FILE.with_name(".env.tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    os.replace(tmp, ENV_FILE)


def set_hub(hub: str) -> None:
    """Point the hub at the chosen subscription login (Hermes config backed up first)."""
    if not have("hermes") or hub not in HUB_MODEL:
        return
    cur = sh(["hermes", "config", "get", "model.provider"])[1].strip().splitlines()[-1:]
    if cur and cur[0].strip() == hub:
        return
    cfg = sh(["hermes", "config", "path"])[1].strip()
    if cfg and Path(cfg).exists():
        bk = ROOT / "backups" / f"setup-{time.strftime('%Y%m%d-%H%M%S')}"
        bk.mkdir(parents=True, exist_ok=True)
        shutil.copy2(cfg, bk / Path(cfg).name)
    sh(["hermes", "config", "set", "model.provider", hub])
    sh(["hermes", "config", "set", "model.default", HUB_MODEL[hub]])


def agents_arg() -> str:
    return ",".join(agent_set.enabled())


def do(body: dict) -> dict:
    a = str(body.get("action") or "")
    term = bool(body.get("terminal"))
    if a == "name":
        write_name(body.get("name", ""))
        return {"ok": True}
    if a == "agents":
        picked = agent_set.save([x for x in body.get("agents") or [] if isinstance(x, str)])
        hub = body.get("hub") if "codex" in picked and "claude" in picked else ("openai-codex" if "codex" in picked else "anthropic")
        set_hub(str(hub or "openai-codex"))
        return {"ok": True, "agents": picked}
    if a == "install":
        t = str(body.get("tool") or "")
        if t == "git":  # Apple's own installer window (git + python3)
            sh(["xcode-select", "--install"])
            return {"ok": True, "apple": True}
        if t not in TOOLS:
            return {"ok": False, "error": "unknown tool"}
        return {"ok": True, "job": job([str(ROOT / "bin" / "install-tool"), t], f"Installing {t}")}
    if a == "signin":
        who = str(body.get("who") or "")
        hub = sh(["hermes", "config", "get", "model.provider"])[1].strip().splitlines()[-1:] or ["openai-codex"]
        hub = hub[0].strip() if hub[0].strip() in HUB_MODEL else "openai-codex"
        cmds = {"claude": ["claude", "auth", "login", "--claudeai"], "codex": ["codex", "login"],
                "hub": ["hermes", "auth", "add", hub, "--type", "oauth"] + (["--browser"] if hub == "openai-codex" else [])}
        if who not in cmds:
            return {"ok": False, "error": "unknown sign-in"}
        if term:
            return in_terminal(" ".join(shlex.quote(c) for c in cmds[who]))
        return {"ok": True, "job": job(cmds[who], f"Signing in ({who})")}
    if a in ("files", "services", "cert", "motion"):
        cmd = ["bin/setup-terminal", "--yes", "--only", a, "--agents", agents_arg()]
        if a == "services":
            cmd.append("--services")
        return {"ok": True, "job": job(cmd, a)}
    if a == "password":
        pw = str(body.get("password") or "")
        if len(pw) < 8:
            return {"ok": False, "error": "At least 8 characters, please."}
        write_password(pw)
        return {"ok": True}
    if a == "ts_install":
        sh(["open", "macappstore://apps.apple.com/app/tailscale/id1475387142"])
        return {"ok": True}
    if a == "ts_dns":
        sh(["open", "https://login.tailscale.com/admin/dns"])
        return {"ok": True}
    if a == "ts_serve":
        ts = tailscale()
        if not ts:
            return {"ok": False, "error": "Tailscale isn't installed yet."}
        return {"ok": True, "job": job(ts + ["serve", "--bg", str(ports.saved()["tailscale"])], "Sharing on Tailscale")}
    if a == "free_port":  # quit the app holding a port Tabbie can't do without (ports.free refuses any other port)
        p = body.get("port")
        if not isinstance(p, int):
            return {"ok": False, "error": "Which port?"}
        return ports.free(p)
    if a == "seen":  # a step was shown here (done or skipped): the WebUI won't offer it again after an update
        setup_news.mark([str(i) for i in (body.get("ids") or [])][:20])
        return {"ok": True}
    if a == "op_signup":
        sh(["open", "https://1password.com/sign-up"])
        return {"ok": True}
    if a == "op_download":
        sh(["open", "https://1password.com/downloads/mac"])
        return {"ok": True}
    if a == "op_cli":
        sh(["open", "https://developer.1password.com/docs/cli/get-started/"])
        return {"ok": True}
    if a == "op_vault":  # signs in with Touch ID (1Password asks), then makes the vault if it's missing
        _OP_CACHE.clear()
        script = (f'op vault list >/dev/null && echo "Signed in to 1Password" && '
                  f'(op vault get {shlex.quote(vault.VAULT)} >/dev/null 2>&1 && echo "Vault {vault.VAULT} is there" || '
                  f'(op vault create {shlex.quote(vault.VAULT)} --description "Secrets Tabbie can use" >/dev/null && echo "Made the vault {vault.VAULT}"))')
        return {"ok": True, "job": job(["/bin/sh", "-c", script], "1Password")}
    if a == "op_web":
        sh(["open", "https://my.1password.com/"])
        return {"ok": True}
    if a == "op_token":  # straight into the Keychain; never logged or echoed back
        _OP_CACHE.clear()
        try:
            vault.save_token(str(body.get("token") or ""))
        except vault.SecretError as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": True}
    if a == "check":
        return {"ok": True, "job": job(["bin/hub", "health"], "Health check")}
    if a == "open":
        sh(["open", state()["open_url"]])
        return {"ok": True}
    return {"ok": False, "error": "unknown action"}


# ── http ─────────────────────────────────────────────────────────────────────────────────────────
class Handler(BaseHTTPRequestHandler):
    server_version = "tabbie-setup/1"

    def log_message(self, *a):
        pass

    def _host_ok(self) -> bool:
        return self.headers.get("Host", "") in (f"127.0.0.1:{PORT}", f"localhost:{PORT}")

    def _authed(self) -> bool:
        c = self.headers.get("Cookie", "")
        return any(p.strip() == f"tabbie_setup={TOKEN}" for p in c.split(";"))

    def _send(self, code: int, body, ctype="application/json", headers=None):
        raw = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if not self._host_ok():
            return self._send(403, {"error": "forbidden"})
        u = urlsplit(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if u.path == "/" and q.get("t") and secrets.compare_digest(q["t"], TOKEN):
            return self._send(303, b"", "text/plain", {"Location": "/",
                              "Set-Cookie": f"tabbie_setup={TOKEN}; HttpOnly; SameSite=Strict; Path=/"})
        if not self._authed():
            return self._send(403, b"<p style='font:16px system-ui;padding:2em'>Open the link that bin/setup printed in Terminal.</p>",
                              "text/html; charset=utf-8")
        if u.path == "/":
            return self._send(200, PAGE.read_bytes(), "text/html; charset=utf-8",
                              {"Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                                                          "script-src 'self' 'unsafe-inline'; img-src 'self' data:"})
        if u.path.startswith("/brand/") and u.path[7:] in BRAND and BRAND[u.path[7:]].exists():
            f = BRAND[u.path[7:]]
            return self._send(200, f.read_bytes(), "image/svg+xml" if f.suffix == ".svg" else "image/png")
        if u.path == "/api/state":
            return self._send(200, state())
        if u.path == "/api/job":
            j = JOBS.get(q.get("id", ""))
            if not j:
                return self._send(404, {"error": "no such job"})
            with _LOCK:
                return self._send(200, {k: j[k] for k in ("label", "lines", "done", "ok")})
        return self._send(404, {"error": "not found"})

    def do_POST(self):
        if not self._host_ok() or not self._authed() or self.headers.get("X-Tabbie") != "1" \
                or self.headers.get("Origin") not in (f"http://127.0.0.1:{PORT}", f"http://localhost:{PORT}"):
            return self._send(403, {"error": "forbidden"})
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if n < 0 or n > 8192:
                return self._send(413, {"error": "too large"})
            body = json.loads(self.rfile.read(n) or b"{}")
            if not isinstance(body, dict):
                raise ValueError("bad body")
        except ValueError:
            return self._send(400, {"error": "bad json"})
        if urlsplit(self.path).path == "/api/finish":
            self._send(200, {"ok": True})
            threading.Thread(target=lambda: (time.sleep(0.5), os._exit(0)), daemon=True).start()
            return
        if urlsplit(self.path).path != "/api/do":
            return self._send(404, {"error": "not found"})
        try:
            res = do(body)
        except Exception as exc:  # show the reason, never a traceback
            res = {"ok": False, "error": str(exc)[:200]}
        return self._send(200 if res.get("ok") else 400, res)


def main():
    global PORT
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    PORT = srv.server_address[1]
    url = f"http://127.0.0.1:{PORT}/?t={TOKEN}"
    print(f"\n  Tabbie setup is open in your browser.\n  If it didn't open, paste this link into it:\n\n    {url}\n\n"
          "  Leave this window open until setup says you're done (Ctrl-C to stop).\n", flush=True)
    if "--no-open" not in sys.argv:
        webbrowser.open(url)
    # stop on its own after 3 quiet hours
    threading.Thread(target=lambda: (time.sleep(3 * 3600), os._exit(0)), daemon=True).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


PORT = 0
if __name__ == "__main__":
    main()
