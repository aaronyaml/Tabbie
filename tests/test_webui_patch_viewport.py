"""webui-patches/0008: viewport-fit=cover is in the page's own viewport tag, so iOS sizes the installed app
to the whole screen at launch (added later by script, the page stopped one status-bar height short)."""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "hermes-webui"


def test_every_patch_applies_and_the_viewport_covers_the_screen(tmp_path):
    if not (WEB / ".git").exists():
        pytest.skip("no hermes-webui checkout")
    tar = subprocess.run(["git", "-C", str(WEB), "archive", "HEAD", "api", "static"], capture_output=True, check=True).stdout
    subprocess.run(["tar", "-x", "-C", str(tmp_path)], input=tar, check=True)
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    for p in sorted((ROOT / "webui-patches").glob("*.patch")):
        r = subprocess.run(["git", "-C", str(tmp_path), "apply", str(p)], capture_output=True, text=True)
        assert r.returncode == 0, f"{p.name}: {r.stderr}"
    html = (tmp_path / "static/index.html").read_text()
    tag = next(line for line in html.splitlines() if line.startswith('<meta name="viewport"'))
    assert "viewport-fit=cover" in tag
    assert html.count('name="viewport"') == 1
