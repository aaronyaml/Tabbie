"""Chat continuity (per-chat resume, chat folder, recent turns), briefs sent as files, unfinished background work."""
from __future__ import annotations
import importlib.util, json, shutil, sys, tempfile
from importlib import import_module
from pathlib import Path

import pytest

PKG = Path(__file__).resolve().parents[1] / "plugin" / "command-centre"
if "command_centre" not in sys.modules:
    spec = importlib.util.spec_from_file_location("command_centre", PKG / "__init__.py",
                                                  submodule_search_locations=[str(PKG)])
    _m = importlib.util.module_from_spec(spec); sys.modules["command_centre"] = _m
    spec.loader.exec_module(_m)
cc = sys.modules["command_centre"]
st = import_module("command_centre.state")
router = import_module("command_centre.router")


def _setup(monkeypatch):
    d = Path(tempfile.mkdtemp())
    monkeypatch.setattr(st, "REQUESTS_DIR", d / "req")
    monkeypatch.setattr(st, "SESSIONS_DIR", d / "ses")
    monkeypatch.setattr(cc, "REQUESTS_DIR", d / "req")
    monkeypatch.setattr(cc, "LOCKS_DIR", d / "locks")
    monkeypatch.setattr(cc, "STATE_DIR", d)
    ag = import_module("command_centre.agents")
    monkeypatch.setattr(ag, "REQUESTS_DIR", d / "req")
    monkeypatch.setattr(ag, "AGENTS_INDEX_DIR", d / "agents")
    monkeypatch.setattr(cc, "log_decision", lambda **k: None)
    monkeypatch.setattr(cc, "load_config", lambda: {"executor": {}})
    monkeypatch.setattr(cc, "_CLAUDE_SESSIONS", d / "cs.json")
    monkeypatch.setattr(cc, "_memory_context", lambda r: "")
    return d


def _req(sid, text, project=None):
    return st.Request.create(session_id=sid, route="claude", reason="scoped", forced=False, prompt=text,
                             raw_message=text, project=str(project) if project else None, project_source="t")


def test_worker_sessions_resume_per_chat_not_per_project(monkeypatch):
    d = _setup(monkeypatch)
    proj = d / "proj"; proj.mkdir()
    calls = []
    monkeypatch.setattr(cc, "run_claude", lambda prompt, **k: calls.append((prompt, k)) or {
        "ok": True, "result": "Done.", "billing": "s", "session_id": f"S{len(calls)}"})
    cc._execute(_req("chatA", "build the page", proj))
    cc._execute(_req("chatA", "make it blue", proj))
    cc._execute(_req("chatB", "unrelated test", proj))
    assert calls[0][1]["resume_session"] is None
    assert calls[1][1]["resume_session"] == "S1"           # same chat: continues its own session
    assert calls[2][1]["resume_session"] is None           # another chat never inherits it


def test_chat_without_project_keeps_its_folder_and_recent_turns(monkeypatch):
    d = _setup(monkeypatch)
    s = st.session_state("chatC")
    s["recent"] = [{"role": "user", "content": "make a puppy name list"},
                   {"role": "assistant", "content": "Here are 10 names: Biscuit, …"},
                   {"role": "user", "content": "make it longer"}]
    st.save_session_state("chatC", s)
    seen = []
    monkeypatch.setattr(cc, "run_claude", lambda prompt, **k: seen.append((prompt, k)) or {
        "ok": True, "result": "Done.", "billing": "s"})  # no session id: nothing to resume
    cc._execute(_req("chatC", "make it longer"))
    cc._execute(_req("chatC", "now sort them"))
    assert seen[0][1]["cwd"] == seen[1][1]["cwd"] == str((d / "chat-work" / "chatC").resolve())
    prompt = seen[0][0]
    assert "RECENT CONVERSATION IN THIS CHAT" in prompt and "puppy name list" in prompt
    assert prompt.count("make it longer") == 1  # the request itself, not repeated as history
    assert "this chat's own folder" in prompt


def test_brief_sent_as_a_file_counts_for_routing_and_effort(monkeypatch, tmp_path):
    home = Path.home() / ".cache" / "tabbie-test-brief"
    home.mkdir(parents=True, exist_ok=True)
    try:
        f = home / "brief.md"
        f.write_text("Draft the full set of legal documents: terms and conditions, privacy policy, contracts. " * 3, encoding="utf-8")
        text = f"I've uploaded 1 file(s): {f}"
        got = cc._attached_text(text)
        assert "privacy policy" in got
        d = router.classify((text + "\n\n" + got), {})
        assert d.route == "astra" and router.classify(text, {}).route == "claude"
    finally:
        shutil.rmtree(home, ignore_errors=True)


def test_router_deploy_and_legal_signals():
    legal = ("deploy a team of legal specialists to analyse and provision anything that needs legal sign-off, "
             "t&c, privacy policy, contracts")
    assert router.classify(legal, {}).route == "astra"
    assert router.classify("deploy it to vercel", {}).route == "claude"
    assert router.classify("update the privacy policy date", {}).route == "claude"


def test_reply_that_leaves_background_work_running_is_finished(monkeypatch):
    d = _setup(monkeypatch)
    calls = []

    def run(prompt, **k):
        calls.append((prompt, k))
        if len(calls) == 1:
            k["on_event"]({"type": "system", "subtype": "task_started", "tool_use_id": "a1", "task_id": "t1",
                           "is_backgrounded": True, "task_type": "local_agent", "description": "Legal review"})
            return {"ok": True, "session_id": "S1", "billing": "s",
                    "result": "Both specialists are working. I'll check their work once they report back."}
        return {"ok": True, "session_id": "S1", "billing": "s", "result": "Done: terms and privacy policy drafted."}
    monkeypatch.setattr(cc, "run_claude", run)
    out = cc._execute(_req("chatL", "do the legal docs"))
    assert len(calls) == 2 and calls[1][1]["resume_session"] == "S1" and calls[1][0] == cc._UNFINISHED_NUDGE
    assert "terms and privacy policy drafted" in json.dumps(out)


def test_finished_reply_is_not_resumed(monkeypatch):
    _setup(monkeypatch)
    calls = []
    monkeypatch.setattr(cc, "run_claude", lambda prompt, **k: calls.append(k) or {
        "ok": True, "session_id": "S1", "billing": "s", "result": "Done: it printed hi. I'll check back if you need more."})
    cc._execute(_req("chatM", "run it"))
    assert len(calls) == 1  # no background work started: nothing to finish


def test_project_workspace_label_renames_only(tmp_path, monkeypatch):
    sys.path.insert(0, str(PKG.parents[1]))
    hp = import_module("hmem.projects")
    monkeypatch.setenv("HERMES_WEBUI_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("HERMES_WORKSPACES_DIR", str(tmp_path / "ws"))
    f = tmp_path / "workspaces.json"
    f.write_text(json.dumps([{"path": "/x/other", "name": "other"}, {"path": str(tmp_path / "ws" / "gs-56e2"), "name": "gs-56e2"}]), encoding="utf-8")
    assert hp.label_webui_workspace({"id": "gs-56e2", "name": "GaffSwipe", "status": "active"})
    assert [w["name"] for w in json.loads(f.read_text(encoding="utf-8"))] == ["other", "GaffSwipe"]
    assert not hp.label_webui_workspace({"id": "new-1", "name": "New", "status": "active"})  # never adds
    assert hp.label_webui_workspace({"id": "gs-56e2", "name": "GaffSwipe", "status": "archived"})
    assert [w["name"] for w in json.loads(f.read_text(encoding="utf-8"))] == ["other"]


def test_a_huge_session_is_not_resumed(monkeypatch):
    d = _setup(monkeypatch)
    calls = []
    monkeypatch.setattr(cc, "run_claude", lambda prompt, **k: calls.append(k) or {
        "ok": True, "result": "Done.", "billing": "s", "session_id": f"S{len(calls)}"})
    cc._execute(_req("chatH", "build it"))
    s = json.loads((d / "cs.json").read_text(encoding="utf-8"))
    key = next(iter(s)); s[key]["ctx"] = 150000; (d / "cs.json").write_text(json.dumps(s), encoding="utf-8")
    cc._execute(_req("chatH", "now polish it"))
    assert calls[1]["resume_session"] is None  # over resume_max_context: fresh session, recent turns instead


def test_claude_sign_in_failure_hands_the_job_to_its_gpt_equivalent(monkeypatch):
    _setup(monkeypatch)
    monkeypatch.setattr(cc, "run_claude", lambda prompt, **k: {
        "ok": False, "error": "Claude auth check failed: Claude Code is not logged in", "billing": None})
    monkeypatch.setattr(cc, "agents", lambda: type("A", (), {"has": staticmethod(lambda a: True)})())
    monkeypatch.setattr(cc, "_codex_models_safe", lambda: [])
    got = []
    monkeypatch.setattr(cc, "_astra_takeover", lambda r, reason, choice=None, **k: got.append((reason, choice)) or {"ok": True})
    assert cc._execute(_req("chatX", "fix the bug")) == {"ok": True}
    reason, choice = got[0]
    assert "couldn't sign in" in reason and choice["provider"] == "openai" and choice["effort"]


def test_busy_claude_slots_send_a_new_chat_to_its_gpt_equivalent(monkeypatch, tmp_path):
    from hmem import flockcompat as fcntl
    _setup(monkeypatch)
    pv = import_module("command_centre.providers")
    monkeypatch.setattr(pv, "LOCKS_DIR", tmp_path / "locks")
    (tmp_path / "locks").mkdir()
    monkeypatch.setattr(cc, "agents", lambda: type("A", (), {"has": staticmethod(lambda a: True)})())
    monkeypatch.setattr(cc, "_codex_models_safe", lambda: [])
    got = []
    monkeypatch.setattr(cc, "_astra_takeover", lambda r, reason, choice=None, **k: got.append(reason) or {"ok": True})
    monkeypatch.setattr(cc, "run_claude", lambda prompt, **k: got.append("claude") or {"ok": True, "result": "Done.", "billing": "s"})
    held = open(tmp_path / "locks" / "claude-worker-0.lock", "w", encoding="utf-8"); fcntl.flock(held, fcntl.LOCK_EX)
    try:
        cc._execute(_req("chatBusy", "fix the bug"))
        assert "busy with other chats" in got[-1]
        mine = open(tmp_path / "locks" / "claude-session-chatBusy.lock", "w", encoding="utf-8"); fcntl.flock(mine, fcntl.LOCK_EX)
        assert not pv.WorkerSlot.all_busy(1, "chatBusy")  # its own earlier job: it queues behind itself
        mine.close()
    finally:
        held.close()
    cc._execute(_req("chatFree", "fix the bug"))
    assert got[-1] == "claude"


def _git_repo(d):
    import subprocess as sp
    d.mkdir(parents=True, exist_ok=True)
    for c in (["init", "-q"], ["config", "user.email", "t@t"], ["config", "user.name", "t"]):
        sp.run(["git", *c], cwd=d, check=True)
    (d / "README.md").write_text("x\n", encoding="utf-8"); (d / "auth.py").write_text("def ok():\n    return True\n", encoding="utf-8")
    sp.run(["git", "add", "."], cwd=d, check=True); sp.run(["git", "commit", "-qm", "init"], cwd=d, check=True)


def test_risky_changes_get_a_codex_review_line(monkeypatch, tmp_path):
    _setup(monkeypatch)
    proj = tmp_path / "app"; _git_repo(proj)
    rv = import_module("command_centre.review")
    monkeypatch.setattr(cc, "agents", lambda: type("A", (), {"has": staticmethod(lambda a: True)})())
    monkeypatch.setattr(cc, "_codex_models_safe", lambda: [])
    reviewed = []
    monkeypatch.setattr(rv, "run_review", lambda cwd, diff, why, **k: reviewed.append((diff, why)) or "auth.py:2 — always true — check the session")

    def edit(name):
        def run(prompt, **k):
            (proj / name).write_text((proj / name).read_text(encoding="utf-8") + "# changed\n", encoding="utf-8")
            return {"ok": True, "result": "Done.", "billing": "s"}
        return run
    monkeypatch.setattr(cc, "run_claude", edit("auth.py"))
    out = cc._execute(_req("chatR", "tighten login", proj))
    assert reviewed and reviewed[0][1] == ["auth.py"] and "# changed" in reviewed[0][0]
    assert "Review (" in json.dumps(out) or any("Review (" in p.read_text(encoding="utf-8") for p in (cc.REQUESTS_DIR).rglob("reply-*.md"))
    reviewed.clear()
    monkeypatch.setattr(cc, "run_claude", edit("README.md"))
    cc._execute(_req("chatR2", "fix typo", proj))
    assert not reviewed  # nothing sensitive changed
    assert rv.note("LGTM", "GPT-6.1 Sol").endswith("no problems found in the sensitive changes.")
    # Codex at its limit: a separate Claude reviews; both out: no review
    gate, out_of = cc.limits_gate, {"codex"}
    monkeypatch.setattr(gate, "check", lambda agent, *a, **k: gate.Gate(agent, "blocked" if agent in out_of else "ok"))
    monkeypatch.setattr(cc, "_handover_on", lambda: True)
    monkeypatch.setattr(rv, "run_review", lambda *a, **k: pytest.fail("Codex is at its limit"))
    by = []
    monkeypatch.setattr(rv, "run_claude_review", lambda cwd, diff, why, **k: by.append(k["model"]) or "LGTM")
    snap = rv.snapshot(str(proj))
    (proj / "auth2.py").write_text("x = 1\n", encoding="utf-8")
    req = _req("chatR3", "x", proj)
    assert "separate Opus" in cc._auto_review(req, str(proj), snap, "claude-opus-5-5") and by == ["claude-opus-5-5"]
    out_of.add("claude")
    assert cc._auto_review(req, str(proj), snap, "claude-opus-5-5") is None and len(by) == 1


def test_a_job_records_what_it_changed(monkeypatch, tmp_path):
    _setup(monkeypatch)
    proj = tmp_path / "app"; _git_repo(proj)
    (proj / "README.md").write_text("x\nmine, not the job's\n", encoding="utf-8")  # dirty before the job: left out

    def run(prompt, **k):
        (proj / "auth.py").write_text("def ok():\n    return False\n", encoding="utf-8")
        (proj / "new.txt").write_text("a\nb\nc\n", encoding="utf-8")
        return {"ok": True, "result": "Done.", "billing": "s"}
    monkeypatch.setattr(cc, "run_claude", run)
    monkeypatch.setattr(cc, "_auto_review", lambda *a, **k: None)
    out = cc._execute(_req("chatC", "flip it", proj))
    ch = cc.Request(out["request_id"]).data["changes"]
    assert ch["count"] == 2 and ch["add"] == 4 and ch["del"] == 1
    assert {f["path"]: (f["add"], f["del"], f["new"]) for f in ch["files"]} == {"auth.py": (1, 1, False), "new.txt": (3, 0, True)}
