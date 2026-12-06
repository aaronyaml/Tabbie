"""hmem/ports.py: Tabbie moves its address to a free port when another app has the usual one, keeps the
choice (bookmarks keep working), names the app when no port is left, and only ever quits an app that
is actually blocking Tabbie."""
import json
import shutil
import socket
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from hmem import ports  # noqa: E402


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A fake machine: `taken` maps port -> holder name ("tabbie" = Tabbie's own process)."""
    monkeypatch.setattr(ports, "STATE", tmp_path)
    monkeypatch.setattr(ports, "SAVED", tmp_path / "ports.json")
    monkeypatch.setattr(ports, "ENV_FILE", tmp_path / "ports.env")
    monkeypatch.setattr(ports, "ROOT", tmp_path)  # local.js lives under ROOT/webui-extension
    taken: dict = {}

    def status(port, own=None):
        who = taken.get(port)
        if who is None:
            return {"free": True, "tabbie": False, "holders": []}
        if who == "tabbie":
            return {"free": True, "tabbie": True, "holders": []}
        return {"free": False, "tabbie": False, "holders": [{"pid": 1000 + port, "name": who}] if who != "?" else []}

    monkeypatch.setattr(ports, "status", status)
    monkeypatch.setattr(ports, "_tabbie_pids", lambda: set())
    monkeypatch.setattr(ports, "holders", lambda p: [] if taken.get(p) in (None, "tabbie", "?")
                        else [{"pid": 1000 + p, "name": taken[p]}])
    monkeypatch.setattr(ports, "_is_tabbie", lambda h, own: False)
    return taken


def test_defaults_when_everything_is_free(world):
    r = ports.pick()
    assert r["ports"] == {"https": 443, "http": 80, "tailscale": 8788, "admin": 2019}
    assert r["url"] == "https://hermes.local" and not r["blocked"] and not r["moved"]
    env = (ports.ENV_FILE).read_text()
    assert "TABBIE_HTTPS_PORT=443" in env and "TABBIE_URL=https://hermes.local\n" in env


def test_taken_port_moves_to_next_free_one(world):
    world[443] = "nginx"
    world[80] = "httpd"
    r = ports.pick()
    assert r["ports"]["https"] == 8443 and r["ports"]["http"] == 8080
    assert r["url"] == "https://hermes.local:8443" and set(r["moved"]) == {"https", "http"}
    assert ports.url(scheme="http") == "http://hermes.local:8080"
    assert "TABBIE_URL=https://hermes.local:8443" in ports.ENV_FILE.read_text()


def test_tabbies_own_listener_counts_as_free(world):
    world[443] = "tabbie"
    assert ports.pick()["ports"]["https"] == 443


def test_choice_is_sticky_even_when_443_frees_up(world):
    world[443] = "nginx"
    assert ports.pick()["ports"]["https"] == 8443
    del world[443]
    assert ports.pick()["ports"]["https"] == 8443  # bookmarks keep working


def test_no_free_port_names_the_apps_and_keeps_default(world):
    for p in (443, 8443, 9443):
        world[p] = "Docker"
    r = ports.pick()
    assert r["ports"]["https"] == 443
    b = r["blocked"][0]
    assert b["role"] == "https" and {h["port"] for h in b["holders"]} == {443, 8443, 9443}
    assert "Docker (port 443)" in ports.describe(b) and "tried 443, 8443, 9443" in ports.describe(b)


def test_fixed_web_app_port_is_reported_not_moved(world):
    world[8787] = "java"
    r = ports.pick()
    assert r["fixed"] and r["fixed"][0]["role"] == "webui" and r["fixed"][0]["holders"][0]["name"] == "java"


def test_unknown_holder_is_described_without_a_name(world):
    for p in (80, 8080, 8880):
        world[p] = "?"
    b = ports.pick()["blocked"][0]
    assert b["holders"] == [] and "another app or macOS itself" in ports.describe(b)


def test_free_refuses_a_port_that_isnt_blocking(world, monkeypatch):
    world[443] = "nginx"  # 8443 is free, so 443 isn't blocking anything
    killed = []
    monkeypatch.setattr(ports.os, "kill", lambda pid, sig: killed.append(pid))
    r = ports.free(443)
    assert not r["ok"] and not killed
    assert not ports.free(22)["ok"] and not killed


def test_free_quits_only_the_blocking_app(world, monkeypatch):
    world[8787] = "java"
    killed = []

    def kill(pid, sig):
        killed.append(pid)
        world.pop(8787, None)
    monkeypatch.setattr(ports.os, "kill", kill)
    r = ports.free(8787)
    assert r == {"ok": True, "quit": ["java"]} and killed == [1000 + 8787]


def test_legacy_admin_address_is_kept(world):
    (ports.STATE / "caddy-admin").write_text("localhost:2029\n")
    assert ports.saved()["admin"] == 2029
    assert "TABBIE_CADDY_ADMIN=localhost:2029" in "\n".join(ports.env_lines())


def test_local_js_learns_the_address(world):
    js = ports.ROOT / "webui-extension" / "local.js"
    js.parent.mkdir()
    js.write_text('// x\nwindow.HX_LOCAL = {\n  home: "/h",\n};\n')
    world[443] = "nginx"
    ports.pick()
    assert '  url: "https://hermes.local:8443",' in js.read_text()
    del world[443]
    world[8443] = "other"
    ports.pick()  # 8443 now taken: moves on, and local.js follows (one url line only)
    t = js.read_text()
    assert t.count("url:") == 1 and '"https://hermes.local"' in t


def test_real_probe_sees_a_listening_socket():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen(1)
    port = s.getsockname()[1]
    try:
        st = ports.status(port, own=set())
        assert not st["free"]
        if sys.platform == "darwin":
            assert st["holders"] and st["holders"][0]["pid"]
    finally:
        s.close()


@pytest.mark.skipif(not shutil.which("caddy"), reason="needs caddy")
def test_caddyfile_follows_the_chosen_ports():
    env = {"PATH": "/usr/bin:/bin", "HOME": str(Path.home()), "TABBIE_HTTPS_PORT": "8443", "TABBIE_HTTP_PORT": "8080",
           "TABBIE_TS_PORT": "8798", "TABBIE_URL": "https://hermes.local:8443"}
    out = subprocess.run([shutil.which("caddy"), "adapt", "--config", str(ROOT / "services" / "Caddyfile"),
                          "--adapter", "caddyfile"], capture_output=True, text=True, env=env, timeout=60).stdout
    d = json.loads(out)
    listens = sorted(l for s in d["apps"]["http"]["servers"].values() for l in s["listen"])
    assert set(listens) == {":8080", ":8443", "127.0.0.1:8798"}
    assert "https://hermes.local:8443{http.request.uri}" in out
