"""webui-patches/0004: coming back to the app (phone app switch) must not end a live reply with
"Connection interrupted: the browser lost the live SSE connection". The patch keeps retrying while the
network wakes up, re-arms the reconnect ladder after every successful reconnect, and reattaches a
stream whose socket died silently in the background."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PATCH = ROOT / "webui-patches" / "0004-resume-reconnect.patch"
WEB = ROOT / "hermes-webui"


def _pristine(tmp_path: Path) -> Path:
    """The tested upstream messages.js (HEAD of the hermes-webui checkout), in a scratch git repo."""
    if not (WEB / ".git").exists():
        pytest.skip("no hermes-webui checkout")
    src = subprocess.run(["git", "-C", str(WEB), "show", "HEAD:static/messages.js"],
                         capture_output=True, text=True, check=True).stdout
    repo = tmp_path / "w"
    (repo / "static").mkdir(parents=True)
    (repo / "static" / "messages.js").write_text(src, encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    return repo


def test_patch_applies_to_the_tested_webui(tmp_path):
    repo = _pristine(tmp_path)
    r = subprocess.run(["git", "-C", str(repo), "apply", str(PATCH)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    js = (repo / "static" / "messages.js").read_text(encoding="utf-8")
    # one failed probe right after returning is retried with backoff, not turned into an error
    assert "_RESUME_RETRY_DELAYS=[1000,2000,3000,5000,8000,12000,20000]" in js
    # a second (third, …) drop in the same reply gets the full reconnect ladder again
    assert js.count("_rearmReconnect();") == 2 and "_reconnectCycles<12" in js
    # a socket that died silently in the background is reattached on return
    assert "_bindSidebarIdleRecovery(LIVE_STREAMS[activeSid]);\n    _bindResumeWatch();" in js
    # the sidebar idle probe no longer fails the turn on a network blip
    assert "if(isCurrent()) _handleStreamError(live.source);" not in js
    if shutil.which("node"):
        assert subprocess.run(["node", "--check", str(repo / "static" / "messages.js")]).returncode == 0
