"""webui-patches/0005: the app opens fast. Tabbie's ~100 extension files reach the page as one cached
bundle (one .js, one .css) instead of one request each, and the service worker serves files whose URL
changes with their content from its cache instead of re-downloading every script on every load."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PATCHES = sorted((ROOT / "webui-patches").glob("*.patch"))
PATCH = ROOT / "webui-patches" / "0005-fast-load.patch"
WEB = ROOT / "hermes-webui"
EXT = ROOT / "webui-extension"
node = pytest.mark.skipif(not shutil.which("node"), reason="needs node")


def _patched_webui(tmp_path: Path) -> Path:
    """The tested upstream WebUI (HEAD of the hermes-webui checkout) with every Tabbie patch applied."""
    if not (WEB / ".git").exists():
        pytest.skip("no hermes-webui checkout")
    repo = tmp_path / "w"
    repo.mkdir()
    tar = subprocess.run(["git", "-C", str(WEB), "archive", "HEAD", "api", "static"], capture_output=True, check=True).stdout
    subprocess.run(["tar", "-x", "-C", str(repo)], input=tar, check=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    for p in PATCHES:
        r = subprocess.run(["git", "-C", str(repo), "apply", str(p)], capture_output=True, text=True)
        assert r.returncode == 0, f"{p.name}: {r.stderr}"
    return repo


@pytest.fixture(scope="module")
def webui(tmp_path_factory):
    return _patched_webui(tmp_path_factory.mktemp("fastload"))


def _run_py(webui: Path, code: str, env_extra: dict, tmp: Path) -> dict:
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp), "HERMES_WEBUI_EXTENSION_MANIFEST": "extensions.json", **env_extra}
    r = subprocess.run([sys.executable, "-I", "-c", code], cwd=webui, env=env, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr[-3000:]
    return json.loads(r.stdout.strip().splitlines()[-1])


_HARNESS = textwrap.dedent('''
    import io, json, sys
    sys.path.insert(0, ".")
    from urllib.parse import urlsplit
    import api.extensions as ext

    class H:
        def __init__(self, ae="gzip"):
            self.headers = {"Accept-Encoding": ae}
            self.out = {}; self.status = None; self.wfile = io.BytesIO()
        def send_response(self, s): self.status = s
        def send_header(self, k, v): self.out[k] = v
        def end_headers(self): pass

    def get(url, ae=""):
        h = H(ae); ext.serve_extension_static(h, urlsplit(url)); return h

    page = ext.inject_extension_tags("<html><head></head><body></body></html>")
    res = {"page": page}
    import re
    m = re.findall(r'(?:src|href)="(extensions/_bundle\\.[0-9a-f]{16}\\.(?:js|css))"', page)
    res["bundles"] = m
    for u in m:
        h = get("/" + u)
        res[u.rsplit(".", 1)[1]] = {"status": h.status, "cache": h.out.get("Cache-Control"), "body": h.wfile.getvalue().decode()}
        hz = get("/" + u, "gzip")
        res[u.rsplit(".", 1)[1]]["gz"] = hz.out.get("Content-Encoding")
    h = get("/extensions/_bundle.0000000000000000.js")
    res["unknown"] = {"status": h.status, "cache": h.out.get("Cache-Control"), "same": h.wfile.getvalue().decode() == res.get("js", {}).get("body")}
    print(json.dumps(res))
''')


def _ext_dir(tmp: Path) -> Path:
    d = tmp / "ext"
    d.mkdir()
    (d / "a.js").write_text("(() => { 'use strict'; window.A = 1; })();\n// trailing comment, no newline", encoding="utf-8")
    (d / "b.js").write_text("(() => { throw new Error('b breaks'); })();\n", encoding="utf-8")
    (d / "c.js").write_text("(() => { window.C = window.A + 1; })();\n", encoding="utf-8")
    (d / "a.css").write_text(".a { background: url(\"brand/x.png?v=1\"); }\n", encoding="utf-8")
    (d / "b.css").write_text(".b { color: red }\n", encoding="utf-8")
    (d / "extensions.json").write_text(json.dumps({"extensions": [
        {"id": "a", "scripts": ["a.js?v=1"], "stylesheets": ["a.css?v=1"]},
        {"id": "b", "scripts": ["b.js?v=1"], "stylesheets": ["b.css?v=1"]},
        {"id": "c", "scripts": ["c.js?v=2"], "stylesheets": []},
    ]}), encoding="utf-8")
    return d


def test_patch_applies_after_the_others(webui):
    sw = (webui / "static" / "sw.js").read_text(encoding="utf-8")
    assert "function immutableAsset(url)" in sw and "tabbie-assets-v1" in sw
    assert "_bundle_urls(config)" in (webui / "api" / "extensions.py").read_text(encoding="utf-8")


def test_page_gets_one_bundle_per_kind_in_manifest_order(webui, tmp_path):
    res = _run_py(webui, _HARNESS, {"HERMES_WEBUI_EXTENSION_DIR": str(_ext_dir(tmp_path))}, tmp_path)
    assert len(res["bundles"]) == 2, res["page"]
    assert "a.js" not in res["page"] and "a.css" not in res["page"]
    js, css = res["js"], res["css"]
    assert js["status"] == 200 and js["cache"] == "private, max-age=31536000, immutable"
    assert css["status"] == 200 and css["cache"] == "private, max-age=31536000, immutable"
    assert js["gz"] == "gzip"
    body = js["body"]
    assert body.index("window.A = 1") < body.index("b breaks") < body.index("window.C")
    assert body.count("}catch(e){console.error('[extension] '+") == 3
    assert not body.startswith("(") and body.startswith(";")  # a file's "use strict" never becomes the bundle's
    assert css["body"].index(".a {") < css["body"].index(".b {")
    # a bundle from before a restart still gets today's bundle, but never cached
    assert res["unknown"] == {"status": 200, "cache": "no-store", "same": True}


@node
def test_one_failing_extension_does_not_stop_the_rest(webui, tmp_path):
    res = _run_py(webui, _HARNESS, {"HERMES_WEBUI_EXTENSION_DIR": str(_ext_dir(tmp_path))}, tmp_path)
    js = tmp_path / "bundle.js"
    js.write_text("globalThis.window = globalThis; const errs = []; console.error = (...a) => errs.push(String(a[0]));\n"
                  + res["js"]["body"] + "\nconsole.log(JSON.stringify({A: window.A, C: window.C, errs}));\n", encoding="utf-8")
    out = json.loads(subprocess.run(["node", str(js)], capture_output=True, text=True, check=True).stdout)
    assert out == {"A": 1, "C": 2, "errs": ["[extension] b.js failed"]}


def test_bundle_follows_file_changes_and_can_be_turned_off(webui, tmp_path):
    d = _ext_dir(tmp_path)
    first = _run_py(webui, _HARNESS, {"HERMES_WEBUI_EXTENSION_DIR": str(d)}, tmp_path)["bundles"]
    (d / "c.js").write_text("(() => { window.C = 3; })();\n", encoding="utf-8")
    second = _run_py(webui, _HARNESS, {"HERMES_WEBUI_EXTENSION_DIR": str(d)}, tmp_path)["bundles"]
    assert first[0] == second[0] and first[1] != second[1]  # css unchanged, js is a new URL
    off = _run_py(webui, _HARNESS, {"HERMES_WEBUI_EXTENSION_DIR": str(d), "HERMES_WEBUI_EXTENSION_BUNDLE": "0"}, tmp_path)
    assert off["bundles"] == [] and 'src="extensions/a.js?v=1"' in off["page"] and 'href="extensions/b.css?v=1"' in off["page"]


@node
def test_service_worker_caches_only_files_whose_url_changes_with_them(webui, tmp_path):
    sw = (webui / "static" / "sw.js").read_text(encoding="utf-8")
    fns = re.search(r"const CDN_PINNED = .*?\n(function immutableAsset.*?\n}\n).*?(function assetKey.*?\n}\n)", sw, re.S)
    cdn = re.search(r"const CDN_PINNED = .*?;\n", sw).group(0)
    script = tmp_path / "sw_rules.js"
    script.write_text("const self = { location: new URL('https://hermes.local/sw.js') };\n" + cdn + fns.group(1) + fns.group(2) + textwrap.dedent('''
        const yes = [
          'https://hermes.local/static/ui.js?v=exp-v0.52.568-dirty-13dfe7f2',
          'https://hermes.local/extensions/apple-skin.css?v=19',
          'https://hermes.local/extensions/_bundle.0123456789abcdef.js',
          'https://hermes.local/static/vendor/katex/0.16.22/katex.min.js?v=x',
          'https://cdn.jsdelivr.net/npm/xterm@5.3.0/lib/xterm.js',
        ];
        const no = [
          'https://hermes.local/',
          'https://hermes.local/session/abc',
          'https://hermes.local/static/ui.js',
          'https://hermes.local/api/sessions?v=1',
          'https://hermes.local/sw.js?v=1',
          'https://hermes.local/static/login.js?v=1',
          'https://hermes.local/static/pwa-startup.js?v=1',
          'https://hermes.local/static/pwa-startup.js?orig=1&v=1',
          'https://hermes.local/extensions/extensions.json',
          'https://hermes.local/extensions/push-sw.js',
          'https://cdn.jsdelivr.net/npm/xterm@latest/lib/xterm.js',
          'https://evil.example/static/ui.js?v=1',
        ];
        const key = (u) => assetKey(new URL(u));
        console.log(JSON.stringify({
          yes: yes.filter((u) => !immutableAsset(new URL(u))),
          no: no.filter((u) => immutableAsset(new URL(u))),
          sameBundle: key('https://h.local/extensions/_bundle.0123456789abcdef.js') === key('https://h.local/extensions/_bundle.fedcba9876543210.js'),
          jsCssApart: key('https://h.local/extensions/_bundle.0123456789abcdef.js') !== key('https://h.local/extensions/_bundle.0123456789abcdef.css'),
          versions: key('https://h.local/static/ui.js?v=1') === key('https://h.local/static/ui.js?v=2'),
        }));
    '''), encoding="utf-8")
    out = json.loads(subprocess.run(["node", str(script)], capture_output=True, text=True, check=True).stdout)
    assert out == {"yes": [], "no": [], "sameBundle": True, "jsCssApart": True, "versions": True}
    assert subprocess.run(["node", "--check", str(webui / "static" / "sw.js")]).returncode == 0


def test_dirty_version_is_never_ambiguous(webui):
    src = (webui / "api" / "updates.py").read_text(encoding="utf-8")
    assert 'return f"-dirty-t{int(time.time())}"' in src and '\n    return "-dirty"\n' not in src


def _enabled_scripts() -> list[Path]:
    manifest = json.loads((EXT / "extensions.json").read_text(encoding="utf-8"))
    out = []
    for f in (EXT / f.split("?")[0] for e in manifest["extensions"] if e.get("enabled", True) for f in e.get("scripts", [])):
        # local.js is per machine (git-ignored, written by setup): a fresh checkout or CI has only its example
        example = f.with_name(f.stem + ".example.js")
        out.append(f if f.exists() or not example.exists() else example)
    return out


def _code(text: str) -> str:
    """The file without its comments and surrounding whitespace (good enough for a shape check)."""
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    return "\n".join(l for l in text.splitlines() if not l.lstrip().startswith("//")).strip()


def test_every_tabbie_extension_is_safe_to_bundle():
    # Each file is wrapped in try { … } in the bundle: fine for self-contained files, an IIFE
    # "(() => { … })();" or a plain "window.X = …;" assignment, but a top-level declaration would turn
    # block-scoped and vanish from the page's globals.
    for f in _enabled_scripts():
        text = f.read_text(encoding="utf-8")
        code = _code(text)
        assert code.startswith(("(", ";(", "window.", "self.")), f"{f.name}: wrap the file in (() => {{ … }})();"
        assert code.endswith(("})();", "}());", "})()", ");", "};")), f"{f.name}: wrap the file in (() => {{ … }})();"
        assert "document.currentScript" not in text, f"{f.name}: document.currentScript is the bundle's, not the file's"
        assert not re.search(r"^\s*(import|export)\s", text, re.M), f"{f.name}: modules can't be bundled"


@node
def test_tabbie_bundle_parses(tmp_path):
    body = ";\n" + "".join(f"try{{\n{f.read_text(encoding='utf-8')}\n}}catch(e){{}}\n" for f in _enabled_scripts())
    out = tmp_path / "bundle.js"
    out.write_text(body, encoding="utf-8")
    r = subprocess.run(["node", "--check", str(out)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-2000:]
