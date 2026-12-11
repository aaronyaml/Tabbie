"""TB-HO-9: setup says "All done" only once Tabbie's secure address really works: trusted certificate, the
right name, Tabbie answering behind it. A throwaway local CA and HTTPS server stand in for Caddy."""
from __future__ import annotations
import http.server
import importlib.util
import re
import shutil
import ssl
import subprocess
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(not shutil.which("openssl"), reason="needs openssl to make a test CA")


def _server_mod():
    spec = importlib.util.spec_from_file_location("tabbie_setup_server", ROOT / "setup" / "server.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _ca(d: Path, name: str) -> tuple[Path, Path, Path]:
    run = lambda *a: subprocess.run(a, cwd=d, check=True, capture_output=True)
    run("openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj", f"/CN={name} CA",
        "-addext", "basicConstraints=critical,CA:TRUE", "-addext", "keyUsage=critical,keyCertSign,cRLSign",
        "-addext", "subjectKeyIdentifier=hash", "-keyout", f"{name}-ca.key", "-out", f"{name}-ca.crt")
    run("openssl", "req", "-newkey", "rsa:2048", "-nodes", "-subj", "/CN=localhost", "-keyout", f"{name}.key",
        "-out", f"{name}.csr")
    (d / "ext").write_text("subjectAltName=DNS:localhost\nbasicConstraints=CA:FALSE\n"
                           "authorityKeyIdentifier=keyid\nextendedKeyUsage=serverAuth\n")
    run("openssl", "x509", "-req", "-in", f"{name}.csr", "-CA", f"{name}-ca.crt", "-CAkey", f"{name}-ca.key",
        "-CAcreateserial", "-days", "2", "-extfile", "ext", "-out", f"{name}.crt")
    return d / f"{name}-ca.crt", d / f"{name}.crt", d / f"{name}.key"


@pytest.fixture()
def https(tmp_path):
    ca, crt, key = _ca(tmp_path, "good")
    other_ca, _c, _k = _ca(tmp_path, "other")
    state = {"code": 200}

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(state["code"]); self.end_headers(); self.wfile.write(b"login")

        def log_message(self, *a):
            pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(crt, key)
    srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield {"url": f"https://localhost:{srv.server_address[1]}", "ca": ca, "other": other_ca, "state": state}
    srv.shutdown()


def test_working_address_is_ok(https):
    s = _server_mod()
    assert s.https_check(https["url"], ca=https["ca"]) == {"ok": True, "error": ""}


def test_untrusted_certificate_is_not_done(https):
    r = _server_mod().https_check(https["url"], ca=https["other"])
    assert not r["ok"] and "certificate" in r["error"]


def test_tabbie_down_behind_the_proxy_is_not_done(https):
    https["state"]["code"] = 502
    r = _server_mod().https_check(https["url"], ca=https["ca"])
    assert not r["ok"] and "502" in r["error"]


def test_nothing_listening_and_no_address(https):
    s = _server_mod()
    assert not s.https_check("https://localhost:1", ca=https["ca"])["ok"]
    assert s.https_check("http://localhost", ca=https["ca"]) == {"ok": False, "error": "no secure address yet"}


def test_setup_page_only_says_all_done_after_https_works():
    page = (ROOT / "setup" / "page.html").read_text(encoding="utf-8")
    assert "id: 'check', title: 'Final check', done: () => httpsOk() && checkPassed()" in page
    assert re.search(r"id: 'cert'.*httpsOk\(\)", page)
    assert "'You\\'re all set' : " in page and "const allSet = httpsOk() && checkPassed();" in page
    assert "title: 'All done'" not in page
