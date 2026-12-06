"""Tabbie's network ports: picks a free port for each role that can move, remembers it, and says who
holds a port that's taken.

Roles that can move (first free candidate wins; a port Tabbie itself already holds counts as free):
  https      the secure address (https://hermes.local, or https://hermes.local:8443 if 443 is taken)
  http       the phone-certificate download and the redirect to https
  tailscale  the loopback port Tailscale Serve forwards to
  admin      Caddy's admin API
The web app (8787) and its helper (8794) stay fixed: other files point at them. If one is taken,
setup names the app and offers to quit it.

The choice is sticky (state/ports.json) so bookmarks keep working; it only moves when its port gets
taken by another app. state/ports.env has the same values as KEY=VALUE lines for the services
(bin/caddy-run, bin/hermes-mdns, bin/hub read it).

CLI (stdlib only, runs on the Mac's built-in Python 3.9):
  python3 -m hmem.ports pick [--quiet]   choose (keeping what still works), save, print the env lines
  python3 -m hmem.ports show             the saved choice (no probing), as env lines
  python3 -m hmem.ports get ROLE|url     one value
  python3 -m hmem.ports check            JSON: chosen ports, url, and every role that has no free port
  python3 -m hmem.ports free PORT        quit the app holding PORT (only a port that blocks Tabbie)
  python3 -m hmem.ports setup [--ask]    bin/setup's step: pick, report, and (with --ask) offer to quit blockers
"""
from __future__ import annotations

import json
import os
import re
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / "state"
SAVED = STATE / "ports.json"
ENV_FILE = STATE / "ports.env"
HOST = "hermes.local"

# role: (candidates, what it's for)
ROLES = {
    "https": ((443, 8443, 9443), "Tabbie's secure address"),
    "http": ((80, 8080, 8880), "the phone certificate download"),
    "tailscale": ((8788, 8798, 8808), "sharing on Tailscale"),
    "admin": ((2019, 2029, 2039, 2049, 2059), "the HTTPS proxy's admin port"),
}
FIXED = {"webui": (8787, "the Tabbie web app"), "sidecar": (8794, "Tabbie's helper")}
DEFAULTS = {r: c[0] for r, (c, _) in ROLES.items()}
_WIN = os.name == "nt"


# ── who holds a port ─────────────────────────────────────────────────────────────────────────────
def _run(cmd: list, timeout: int = 5) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                              stdin=subprocess.DEVNULL).stdout or ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


def holders(port: int) -> list:
    """Apps listening on PORT that this user can see: [{"pid": 123, "name": "nginx"}]."""
    out, seen = [], set()
    if _WIN:
        for line in _run(["netstat", "-ano", "-p", "TCP"]).splitlines():
            f = line.split()
            if len(f) >= 5 and f[3].upper() == "LISTENING" and f[1].rsplit(":", 1)[-1] == str(port) and f[4].isdigit():
                pid = int(f[4])
                if pid not in seen:
                    seen.add(pid)
                    name = _run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"]).split(",")[0].strip('"\r\n ')
                    out.append({"pid": pid, "name": name or f"process {pid}"})
        return out
    pid = None
    for line in _run(["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-Fpc"]).splitlines():
        if line.startswith("p") and line[1:].isdigit():
            pid = int(line[1:])
        elif line.startswith("c") and pid is not None and pid not in seen:
            seen.add(pid)
            out.append({"pid": pid, "name": line[1:]})
    return out


def _tabbie_pids() -> set:
    """PIDs of Tabbie's own services (LaunchAgents ai.hermes.*)."""
    pids = set()
    if _WIN:  # the Windows supervisor (hmem/winsvc.py) writes state/run/<service>.pid
        for f in (STATE / "run").glob("*.pid"):
            try:
                pids.add(int(f.read_text().strip()))
            except (OSError, ValueError):
                pass
        return pids
    for line in _run(["launchctl", "list"]).splitlines():
        f = line.split("\t")
        if len(f) == 3 and f[2].startswith("ai.hermes.") and f[0].isdigit():
            pids.add(int(f[0]))
    return pids


def _is_tabbie(h: dict, own: set) -> bool:
    if h["pid"] in own:
        return True
    if _WIN:
        return False
    cmd = _run(["ps", "-o", "command=", "-p", str(h["pid"])])
    return str(ROOT) in cmd


def _bind_free(port: int) -> bool:
    """Can something listen on PORT right now? Catches apps lsof can't see (other users, the system)."""
    for fam, addr in ((socket.AF_INET, "0.0.0.0"), (socket.AF_INET6, "::")):
        try:
            s = socket.socket(fam, socket.SOCK_STREAM)
        except OSError:
            continue  # no IPv6 on this machine
        try:
            if _WIN:
                s.setsockopt(socket.SOL_SOCKET, getattr(socket, "SO_EXCLUSIVEADDRUSE", socket.SO_REUSEADDR), 1)
            s.bind((addr, port))
        except OSError:
            return False
        finally:
            s.close()
    return True


def status(port: int, own: set | None = None) -> dict:
    """{"free": bool, "tabbie": bool, "holders": [...]} for one port. Tabbie's own listener counts as free."""
    own = _tabbie_pids() if own is None else own
    hs = holders(port)
    mine = bool(hs) and all(_is_tabbie(h, own) for h in hs)
    others = [h for h in hs if not _is_tabbie(h, own)]
    if others:
        return {"free": False, "tabbie": False, "holders": others}
    if mine:
        return {"free": True, "tabbie": True, "holders": []}
    return {"free": _bind_free(port), "tabbie": False, "holders": []}


# ── the saved choice ─────────────────────────────────────────────────────────────────────────────
def _legacy_admin() -> int | None:
    try:  # bin/tabbie-host used to keep the admin address here
        m = re.search(r":(\d+)\s*$", (STATE / "caddy-admin").read_text())
        return int(m.group(1)) if m else None
    except OSError:
        return None


def saved() -> dict:
    try:
        d = json.loads(SAVED.read_text())
    except (OSError, ValueError):
        d = {}
    out = dict(DEFAULTS)
    if not d.get("admin") and _legacy_admin():
        out["admin"] = _legacy_admin()
    for r in ROLES:
        if isinstance(d.get(r), int) and 0 < d[r] < 65536:
            out[r] = d[r]
    return out


def url(ports: dict | None = None, scheme: str = "https") -> str:
    p = (ports or saved())[scheme]
    return f"{scheme}://{HOST}" + ("" if p == (443 if scheme == "https" else 80) else f":{p}")


def env_lines(ports: dict | None = None) -> list:
    p = ports or saved()
    return [f"TABBIE_HTTPS_PORT={p['https']}", f"TABBIE_HTTP_PORT={p['http']}", f"TABBIE_TS_PORT={p['tailscale']}",
            f"TABBIE_CADDY_ADMIN=localhost:{p['admin']}", f"TABBIE_URL={url(p)}", f"TABBIE_HTTP_URL={url(p, 'http')}"]


def env() -> dict:
    return dict(l.split("=", 1) for l in env_lines())


def _save(ports: dict) -> None:
    STATE.mkdir(parents=True, exist_ok=True)
    for path, text in ((SAVED, json.dumps(ports, indent=1) + "\n"),
                       (ENV_FILE, "# Written by hmem/ports.py (setup / bin/caddy-run). Don't edit.\n"
                                  + "\n".join(env_lines(ports)) + "\n")):
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(text)
        os.replace(tmp, path)
    _update_local_js(url(ports))


def _update_local_js(u: str) -> None:
    """webui-extension/local.js tells the page its own address (the bare-WebUI nudge links to it)."""
    f = ROOT / "webui-extension" / "local.js"
    try:
        js = f.read_text()
    except OSError:
        return
    line = f"  url: {json.dumps(u)},"
    new = re.sub(r"^  url: .*,$", line, js, flags=re.M) if re.search(r"^  url: ", js, re.M) \
        else js.replace("window.HX_LOCAL = {\n", "window.HX_LOCAL = {\n" + line + "\n", 1)
    if new != js:
        f.write_text(new)


# ── choosing ─────────────────────────────────────────────────────────────────────────────────────
def pick(save: bool = True) -> dict:
    """Keep each saved port that still works, else take the first free candidate.
    Returns {"ports": {...}, "url": ..., "moved": [roles], "blocked": [problems], "fixed": [problems]}."""
    own = _tabbie_pids()
    cur = saved()
    ports, moved, blocked = {}, [], []
    taken = set()
    for role, (cands, what) in ROLES.items():
        order = [cur[role]] + [c for c in cands if c != cur[role]]
        seen = {}
        for p in order:
            if p in taken:
                continue
            st = seen[p] = status(p, own)
            if st["free"]:
                ports[role] = p
                break
        if role not in ports:
            ports[role] = cur[role]
            blocked.append({"role": role, "what": what, "ports": list(order),
                            "holders": [dict(h, port=p) for p, st in seen.items() for h in st["holders"]]})
        elif ports[role] != cur[role]:
            moved.append(role)
        taken.add(ports[role])
    fixed = []
    for role, (p, what) in FIXED.items():
        st = status(p, own)
        if not st["free"]:
            fixed.append({"role": role, "what": what, "ports": [p], "holders": [dict(h, port=p) for h in st["holders"]]})
    if save:
        _save(ports)
    return {"ports": ports, "url": url(ports), "moved": moved, "blocked": blocked, "fixed": fixed}


def blocking_ports() -> set:
    """Ports another app holds that leave Tabbie without a working port (the only ones `free` may touch)."""
    r = pick(save=False)
    return {h["port"] for b in r["blocked"] + r["fixed"] for h in b["holders"]}


def free(port: int) -> dict:
    """Quit the app(s) holding PORT, but only when that port is what blocks Tabbie, and never Tabbie itself."""
    if port not in blocking_ports():
        return {"ok": False, "error": f"Port {port} isn't blocking Tabbie."}
    own = _tabbie_pids()
    victims = [h for h in holders(port) if not _is_tabbie(h, own)]
    if not victims:
        return {"ok": False, "error": f"Couldn't see which app holds port {port}. It may belong to another user or macOS itself."}
    for h in victims:
        try:
            if _WIN:
                _run(["taskkill", "/PID", str(h["pid"])])
            else:
                os.kill(h["pid"], signal.SIGTERM)
        except OSError as exc:
            return {"ok": False, "error": f"Couldn't quit {h['name']}: {exc.strerror or exc}"}
    for _ in range(30):
        if not holders(port):
            break
        time.sleep(0.1)
    left = holders(port)
    if left:
        return {"ok": False, "error": f"{left[0]['name']} is still running. Quit it yourself, then try again."}
    return {"ok": True, "quit": [h["name"] for h in victims]}


def describe(b: dict) -> str:
    """One line for a role with no free port: what's blocked and who holds it."""
    names = sorted({f"{h['name']} (port {h['port']})" for h in b["holders"]})
    who = ", ".join(names) if names else "another app or macOS itself"
    if len(b["ports"]) == 1:
        who = ", ".join(sorted({h["name"] for h in b["holders"]})) or "another app or macOS itself"
        return f"Port {b['ports'][0]}, which {b['what']} needs, is in use by {who}."
    ports = ", ".join(str(p) for p in b["ports"])
    return f"No free port for {b['what']} (tried {ports}). In use by {who}."


def setup(ask: bool) -> int:
    """bin/setup's port step: pick, say what moved, and offer to quit whatever leaves a role with no port."""
    r = pick()
    for role in r["moved"]:
        what = ROLES[role][1]
        print(f"  ! {what[0].upper() + what[1:]} uses port {r['ports'][role]} (the usual one is taken).")
    if r["ports"]["https"] != 443:
        print(f"  ! Tabbie's address is {r['url']}")
    for b in r["blocked"] + r["fixed"]:
        print("  ! " + describe(b))
        for p in sorted({h["port"] for h in b["holders"]}):
            names = ", ".join(sorted({h["name"] for h in b["holders"] if h["port"] == p}))
            if not ask:
                print(f"    Quit {names}, then run setup again (or use the setup page's Quit button).")
                continue
            try:
                yes = input(f"    Quit {names} so Tabbie can use port {p}? [y/N] ").strip().lower().startswith("y")
            except EOFError:
                yes = False
            if yes:
                res = free(p)
                print("  ✓ Quit " + ", ".join(res["quit"]) if res["ok"] else "  ! " + res["error"])
    if ask and (r["blocked"] or r["fixed"]):
        r = pick()
    return 1 if r["blocked"] or r["fixed"] else 0


def main(argv: list) -> int:
    cmd = argv[1] if len(argv) > 1 else "show"
    if cmd == "setup":
        return setup("--ask" in argv)
    if cmd == "pick":
        r = pick()
        if "--quiet" not in argv:
            print("\n".join(env_lines(r["ports"])))
        for b in r["blocked"] + r["fixed"]:
            print("BLOCKED " + describe(b), file=sys.stderr)
        return 0
    if cmd == "show":
        print("\n".join(env_lines()))
        return 0
    if cmd == "get" and len(argv) > 2:
        k = argv[2]
        print(url() if k == "url" else url(scheme="http") if k == "http_url" else saved().get(k, FIXED.get(k, ("",))[0]))
        return 0
    if cmd == "check":
        print(json.dumps(pick(save=False)))
        return 0
    if cmd == "free" and len(argv) > 2 and argv[2].isdigit():
        r = free(int(argv[2]))
        print(json.dumps(r))
        return 0 if r["ok"] else 1
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
