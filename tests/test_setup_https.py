"""TB-HO-9: setup says "All done" only once Tabbie's secure address really works: trusted certificate, the
right name, Tabbie answering behind it. A throwaway local CA and HTTPS server stand in for Caddy."""
from __future__ import annotations
import datetime
import http.server
import importlib.util
import re
import ssl
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
x509 = pytest.importorskip("cryptography.x509", reason="needs cryptography to make a test CA")
from cryptography.hazmat.primitives import hashes, serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import ec  # noqa: E402
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID  # noqa: E402


def _server_mod():
    spec = importlib.util.spec_from_file_location("tabbie_setup_server", ROOT / "setup" / "server.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _ca(d: Path, name: str) -> tuple[Path, Path, Path]:
    """A throwaway CA and a localhost certificate it signed, built in Python (the openssl command differs from
    Mac to Mac: LibreSSL, OpenSSL 3, 4, and its config, which made CI reject certificates that passed here)."""
    now = datetime.datetime.now(datetime.timezone.utc)
    start, end = now - datetime.timedelta(hours=1), now + datetime.timedelta(days=2)
    ca_key, key = ec.generate_private_key(ec.SECP256R1()), ec.generate_private_key(ec.SECP256R1())
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, f"{name} CA")])
    ca_ski = x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key())
    ca = (x509.CertificateBuilder().subject_name(ca_name).issuer_name(ca_name).public_key(ca_key.public_key())
          .serial_number(x509.random_serial_number()).not_valid_before(start).not_valid_after(end)
          .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
          .add_extension(x509.KeyUsage(digital_signature=False, content_commitment=False, key_encipherment=False,
                                       data_encipherment=False, key_agreement=False, key_cert_sign=True,
                                       crl_sign=True, encipher_only=False, decipher_only=False), critical=True)
          .add_extension(ca_ski, critical=False)
          .sign(ca_key, hashes.SHA256()))
    leaf = (x509.CertificateBuilder()
            .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])).issuer_name(ca_name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(start).not_valid_after(end)
            .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_subject_key_identifier(ca_ski), critical=False)
            .sign(ca_key, hashes.SHA256()))
    pem = serialization.Encoding.PEM
    (d / f"{name}-ca.crt").write_bytes(ca.public_bytes(pem))
    (d / f"{name}.crt").write_bytes(leaf.public_bytes(pem))
    (d / f"{name}.key").write_bytes(key.private_bytes(pem, serialization.PrivateFormat.PKCS8,
                                                      serialization.NoEncryption()))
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
