"""webui-patches/0006 + 0007: a big chat opens without parsing its hidden model context, the git badge
doesn't load the transcript or run its git calls one by one, and the CDN scripts no longer block the
page. These run the patched upstream WebUI code against throwaway session files."""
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
WEB = ROOT / "hermes-webui"


def _patched_webui(tmp_path: Path) -> Path:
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
    return _patched_webui(tmp_path_factory.mktemp("lazyctx"))


_PRELUDE = '''
import copy, json, os, sys
sys.path.insert(0, ".")
try:
    from api.models import Session, SESSION_DIR
except ImportError as e:  # the WebUI's own dependencies aren't installed in this interpreter
    print(json.dumps({"skip": str(e)})); raise SystemExit(0)

SESSION_DIR.mkdir(parents=True, exist_ok=True)

def big_context(n=400):
    return [{"role": "tool", "tool_call_id": f"c{i}", "content": "x" * 4000 + f" row {i} \\u00e9\\n  \\"quoted\\""} for i in range(n)]

def new_session(sid, ctx):
    s = Session(session_id=sid, title="Lazy test", workspace=os.environ["HOME"])
    s.messages = [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "hello"}]
    s.context_messages = ctx
    s.save(touch_updated_at=False, skip_index=True)
    return s
'''


def _run(webui: Path, tmp: Path, body: str, **env_extra) -> dict:
    home = tmp / "home"
    home.mkdir(exist_ok=True)
    env = {"PATH": "/usr/bin:/bin", "HOME": str(home), "HERMES_HOME": str(tmp / "hh"),
           "HERMES_WEBUI_STATE_DIR": str(tmp / "state"), **env_extra}
    code = _PRELUDE + textwrap.dedent(body)
    r = subprocess.run([sys.executable, "-I", "-c", code], cwd=webui, env=env, capture_output=True, text=True, timeout=180)
    assert r.returncode == 0, r.stderr[-3000:]
    out = json.loads(r.stdout.strip().splitlines()[-1])
    if "skip" in out:
        pytest.skip(f"WebUI dependencies missing: {out['skip']}")
    return out


def test_big_chat_opens_without_parsing_its_model_context(webui, tmp_path):
    out = _run(webui, tmp_path, '''
        ctx = big_context()
        new_session("lazy1", ctx)
        raw = (SESSION_DIR / "lazy1.json").read_bytes()
        data = json.loads(raw)
        s = Session.load("lazy1")
        pending = "context_messages" not in s.__dict__
        same_msgs = s.messages == data["messages"]
        same_ctx = s.context_messages == ctx
        print(json.dumps({"last_key": list(data)[-1], "tail": data["_context_tail"],
                          "tail_ok": int(data["_context_tail"]) == len(raw) - raw.find(b'\\n  "context_messages": '),
                          "pending": pending, "same_msgs": same_msgs, "same_ctx": same_ctx,
                          "loaded_now": "context_messages" in s.__dict__}))
    ''')
    assert out["last_key"] == "context_messages"
    assert out["tail_ok"], out
    assert out["pending"], "the context should stay on disk until something reads it"
    assert out["same_msgs"] and out["same_ctx"] and out["loaded_now"]


def test_saving_a_lazily_loaded_chat_keeps_its_context(webui, tmp_path):
    out = _run(webui, tmp_path, '''
        ctx = big_context()
        new_session("lazy2", ctx)
        s = Session.load("lazy2")
        s.title = "Renamed"
        s.save(touch_updated_at=False, skip_index=True)   # context never touched before this save
        data = json.loads((SESSION_DIR / "lazy2.json").read_bytes())
        again = Session.load("lazy2")
        print(json.dumps({"ctx_kept": data["context_messages"] == ctx, "title": data["title"],
                          "reloaded_ctx": again.context_messages == ctx}))
    ''')
    assert out == {"ctx_kept": True, "title": "Renamed", "reloaded_ctx": True}


def test_snapshots_and_copies_of_a_lazy_chat_work(webui, tmp_path):
    out = _run(webui, tmp_path, '''
        from api.session_ops import snapshot_session_state, restore_session_state
        ctx = big_context()
        new_session("lazy3", ctx)
        s = Session.load("lazy3")
        clone = copy.deepcopy(s)                      # a lazy session deep-copies without loading
        snap = snapshot_session_state(s)              # a snapshot carries the real context
        s.context_messages = ctx[:2]
        restore_session_state(s, snap)
        print(json.dumps({"clone_ctx": clone.context_messages == ctx, "snap_has_ctx": snap.get("context_messages") == ctx,
                          "restored": s.context_messages == ctx}))
    ''')
    assert out == {"clone_ctx": True, "snap_has_ctx": True, "restored": True}


def test_a_newer_file_wins_over_a_stale_loader(webui, tmp_path):
    out = _run(webui, tmp_path, '''
        ctx = big_context()
        new_session("lazy4", ctx)
        stale = Session.load("lazy4")
        other = Session.load("lazy4"); other.context_messages = ctx[:3]; other.save(touch_updated_at=False, skip_index=True)
        print(json.dumps({"n": len(stale.context_messages)}))
    ''')
    assert out == {"n": 3}


def test_foreign_layouts_small_chats_and_the_switch_load_everything(webui, tmp_path):
    out = _run(webui, tmp_path, '''
        ctx = big_context()
        new_session("lazy5", ctx)
        # another writer re-serializes the file and appends a key after the context: no lazy path
        p = SESSION_DIR / "lazy5.json"
        d = json.loads(p.read_bytes()); d["last_usage"] = {"x": 1}
        p.write_text(json.dumps(d, indent=2), encoding="utf-8")
        foreign = Session.load("lazy5")
        new_session("small", big_context(3))
        small = Session.load("small")
        new_session("lazy6", ctx)
        os.environ["HERMES_WEBUI_LAZY_CONTEXT"] = "0"
        off = Session.load("lazy6")
        print(json.dumps({"foreign_eager": "context_messages" in foreign.__dict__,
                          "foreign_ctx": foreign.context_messages == ctx, "small_eager": "context_messages" in small.__dict__,
                          "off_eager": "context_messages" in off.__dict__}))
    ''')
    assert out == {"foreign_eager": True, "foreign_ctx": True, "small_eager": True, "off_eager": True}


def test_git_status_reports_the_same_counts_with_parallel_calls(webui, tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    g = lambda *a: subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True)
    g("init", "-q", "-b", "main")
    g("config", "user.email", "t@example.invalid")
    g("config", "user.name", "t")
    (repo / "a.txt").write_text("one\n")
    (repo / "b.txt").write_text("two\n")
    g("add", ".")
    g("commit", "-qm", "init")
    (repo / "a.txt").write_text("one changed\n")          # unstaged
    (repo / "b.txt").write_text("two staged\n")
    g("add", "b.txt")                                      # staged
    (repo / "new.txt").write_text("new\n")                # untracked
    out = _run(webui, tmp_path, f'''
        from api.workspace_git import git_status
        st = git_status({str(repo)!r})
        print(json.dumps({{"branch": st["branch"], "totals": st["totals"]}}))
    ''')
    assert out["branch"] == "main"
    t = out["totals"]
    assert (t["staged"], t["unstaged"], t["untracked"]) == (1, 1, 1), t


def test_git_badge_reads_metadata_only_and_is_cached_briefly(webui):
    routes = (webui / "api" / "routes.py").read_text()
    block = routes[routes.index('if parsed.path == "/api/git-info":'):]
    block = block[:block.index('if parsed.path == "/api/commands":')]
    assert "get_session(sid, metadata_only=True)" in block
    assert "_GIT_INFO_CACHE" in block and "_GIT_INFO_TTL_S" in block
    # any git action from the workspace panel clears the cache so the badge never lags it
    assert re.search(r'if parsed\.path\.startswith\("/api/git/"\):\s*\n\s*_GIT_INFO_CACHE\.clear\(\)', routes)


def test_cdn_scripts_are_deferred_and_late_code_still_gets_highlighted(webui):
    html = (webui / "static" / "index.html").read_text()
    cdn = re.findall(r'<script[^>]*src="https://cdn\.jsdelivr\.net[^"]*"', html)
    assert len(cdn) == 5 and all(" defer " in tag for tag in cdn), cdn
    assert "highlightCode()" in html and "DOMContentLoaded" in html
