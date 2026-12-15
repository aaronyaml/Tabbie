"""TB-HO-5: workers keep running while the user asks for status; Ask / Steer / Pause / Cancel are distinct;
missed updates replay from a durable cursor; a run cut off by a restart resumes its own session from the
checkpoint, once, without repeating finished work. Synthetic: fake worker processes, no CLI, no accounts.

Set TB_HO5_TRACE=<file> to write the timestamped parallel-worker trace (evidence for the handoff)."""
from __future__ import annotations
import importlib, importlib.util, json, os, subprocess, sys, textwrap, time
from pathlib import Path

import pytest
import signal

from cc_helpers import cc, request, st, wire

PKG = Path(__file__).resolve().parents[1] / "plugin" / "command-centre"
rc = importlib.import_module("command_centre.runctl")
SID = "webui-sess-ho5"


def _sidecar():
    spec = importlib.util.spec_from_file_location("cc_sidecar_ho5", PKG / "sidecar.py")
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m


def _wire_sidecar(sc, tmp_path, monkeypatch):
    reqs = tmp_path / "requests"
    reqs.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(sc.common, "REQUESTS_DIR", reqs)
    monkeypatch.setattr(sc.common, "LOCKS_DIR", tmp_path / "locks")
    monkeypatch.setattr(sc.agents, "REQUESTS_DIR", reqs)
    monkeypatch.setattr(sc.agents, "AGENTS_INDEX_DIR", tmp_path / "agents")
    monkeypatch.setattr(sc, "_is_worker", lambda pid: True)  # the fake workers are python, not claude/codex
    return reqs


def _fake_request(sc, reqs, rid, prompt, *, status="executing", sid=SID):
    d = reqs / rid
    d.mkdir(parents=True, exist_ok=True)
    sc.common.write_json(d / "request.json", {"id": rid, "session_id": sid, "status": status, "route": "claude",
                                              "original_prompt": prompt, "created": "2026-12-10T15:00:00"})
    run = sc.agents.AgentRun(rid, sid)
    run.start_main("Claude Code", "claude", now=time.time() - 30)
    run.save(force=True)
    return d


# A fake worker: counts its own steps into a file. A restart would reset the count and change the pid.
WORKER = textwrap.dedent("""
    import sys, time
    out, steps = sys.argv[1], int(sys.argv[2])
    for i in range(1, steps + 1):
        with open(out, "a") as f:
            f.write(f"{time.time():.3f} step {i}\\n")
        time.sleep(0.15)
""")


def _spawn(tmp_path, name, steps):
    script = tmp_path / "worker.py"
    script.write_text(WORKER, encoding="utf-8")
    out = tmp_path / f"{name}.log"
    p = subprocess.Popen([sys.executable, str(script), str(out), str(steps)], start_new_session=True)
    return p, out


def _steps(out: Path) -> list[int]:
    try:
        return [int(ln.split()[-1]) for ln in out.read_text().splitlines() if ln.strip()]
    except OSError:
        return []


# ------------------------------------------------------------------------------------------ classify
@pytest.mark.parametrize("text,kind", [
    ("how's it going?", "ask"), ("status", "ask"), ("?", "ask"), ("what's left?", "ask"),
    ("any progress on the tests?", "ask"), ("what evidence do you have so far?", "ask"),
    ("ask: is the build green", "ask"),
    ("also update the README", "steer"), ("use pnpm instead of npm", "steer"),
    ("can you also check the footer?", "steer"), ("what if you use a grid instead?", "steer"),
    ("steer: what about the footer?", "steer"),
    ("pause", "pause"), ("hold on a sec", "pause"), ("cancel", "cancel"), ("stop it", "cancel"),
])
def test_classify_keeps_ask_steer_pause_cancel_apart(text, kind):
    assert rc.classify(text)[0] == kind


def test_continue_is_resume_only_when_paused():
    assert rc.classify("continue", paused=True)[0] == "resume"
    assert rc.classify("continue", paused=False)[0] == "steer"


# ------------------------------------------------------------------------------------------ checkpoint
def _assistant(mid, *blocks, sid="sess-1", parent=None):
    return {"type": "assistant", "session_id": sid, "parent_tool_use_id": parent,
            "message": {"id": mid, "content": list(blocks)}}


def _tool(tid, name, **inp):
    return {"type": "tool_use", "id": tid, "name": name, "input": inp}


def _result(tid, err=False):
    return {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": tid, "is_error": err}]}}


def test_checkpoint_counts_each_model_call_once_and_tracks_tool_states(tmp_path, monkeypatch):
    wire(tmp_path, monkeypatch)
    monkeypatch.setattr(rc.common, "REQUESTS_DIR", tmp_path / "req")
    r = request("fix it", sid=SID)
    obs = rc.observer(r.id, cwd=str(tmp_path))
    obs({"type": "system", "subtype": "init", "session_id": "sess-1", "model": "claude-opus-5-5"})
    obs(_assistant("m1", {"type": "text", "text": "Looking"}))
    obs(_assistant("m1", _tool("t1", "Read", file_path="/a.py")))   # same model call, another block
    obs(_result("t1"))
    obs(_assistant("m2", _tool("t2", "Edit", file_path="/a.py")))
    obs(_result("t2"))
    obs(_assistant("m3", _tool("t3", "Bash", command="git push")))  # cut off here
    cp = json.loads((r.dir / "checkpoint.json").read_text())
    assert cp["session_id"] == "sess-1" and cp["model_calls"] == 3
    assert {k: v["state"] for k, v in cp["tools"].items()} == {"t1": "done", "t2": "done", "t3": "started"}
    plan = rc.recovery_plan(r.id)
    assert plan["resumable"] and plan["done"] == ["Edit: /a.py"] and plan["uncertain"] == ["Bash: git push"]
    ev, last = rc.events_after(r.id, 0)
    assert [e["seq"] for e in ev] == list(range(1, last + 1))  # ordered, gap-free
    assert ev[0]["kind"] == "started" and ev[-1]["text"] == "Bash: git push"


# ------------------------------------------------------------------------------------------ parallel workers + Ask
def test_two_parallel_workers_finish_untouched_while_the_user_asks_for_status(tmp_path, monkeypatch):
    sc = _sidecar()
    reqs = _wire_sidecar(sc, tmp_path, monkeypatch)
    trace = []
    t0 = time.time()

    def log(who, what):
        trace.append({"t": round(time.time() - t0, 3), "who": who, "what": what})

    workers = {}
    for name, rid, prompt in (("A", "20261210-150000-aaaaaa", "build the login page"),
                              ("B", "20261210-150001-bbbbbb", "write the API tests")):
        sid = f"{SID}-{name}"
        d = _fake_request(sc, reqs, rid, prompt, sid=sid)
        p, out = _spawn(tmp_path, name, 20)
        sc.common.write_json(d / "live.json", {"open": True, "pid": p.pid})
        workers[name] = {"sid": sid, "rid": rid, "dir": d, "proc": p, "out": out, "pid": p.pid}
        log(name, f"worker started pid={p.pid}")
    asks = ["how's it going?", "status", "what's left?", "any progress on the tests?", "what evidence do you have so far?"]
    answers = 0
    for i in range(3):
        for name, w in workers.items():
            for q in asks:
                code, res = sc.worker_message({"session": w["sid"], "text": q, "mode": "auto"})
                assert code == 200 and res["kind"] == "ask" and res["request_id"] == w["rid"]
                assert "not interrupted" in res["answer"] and "Working" in res["answer"]
                answers += 1
            log(name, f"round {i + 1}: {len(asks)} status questions answered (steps so far {len(_steps(w['out']))})")
        time.sleep(0.4)
    for name, w in workers.items():
        assert w["proc"].wait(15) == 0
        log(name, f"worker finished exit=0 steps={len(_steps(w['out']))}")
    for w in workers.values():
        assert _steps(w["out"]) == list(range(1, 21))      # every step once, in order: never restarted or interrupted
        assert w["proc"].pid == w["pid"]
        assert not (w["dir"] / "inbox.jsonl").exists()      # nothing reached the worker: no extra context or calls
        ev, _ = sc.runctl.events_after(w["rid"], 0)
        assert sum(1 for e in ev if e["kind"] == "ask") == 3 * len(asks)
    assert answers == 30
    if os.environ.get("TB_HO5_TRACE"):
        Path(os.environ["TB_HO5_TRACE"]).write_text(json.dumps({"test": "parallel workers + status questions",
                                                                "trace": trace, "answers": answers}, indent=2))


def test_steer_still_reaches_the_named_run_with_an_ack(tmp_path, monkeypatch):
    sc = _sidecar()
    reqs = _wire_sidecar(sc, tmp_path, monkeypatch)
    d = _fake_request(sc, reqs, "20261210-150002-cccccc", "build the login page")
    p, _ = _spawn(tmp_path, "S", 30)
    try:
        sc.common.write_json(d / "live.json", {"open": True, "pid": p.pid})
        code, res = sc.worker_message({"session": SID, "text": "also add a forgot-password link", "mode": "auto"})
        assert res["ok"] and res["kind"] == "steer" and res["target"] == "build the login page"
        line = json.loads((d / "inbox.jsonl").read_text().splitlines()[0])
        assert line["mode"] == "queue" and line["id"] == res["id"]  # next step, not an interrupt
    finally:
        p.kill()


# ------------------------------------------------------------------------------------------ Pause / Resume / Cancel
@pytest.mark.skipif(not hasattr(signal, "SIGSTOP"), reason="pausing freezes the worker with SIGSTOP, which Windows lacks")
def test_pause_waits_for_a_safe_point_then_freezes_and_resume_continues_the_same_process(tmp_path, monkeypatch):
    sc = _sidecar()
    reqs = _wire_sidecar(sc, tmp_path, monkeypatch)
    rid = "20261210-150003-dddddd"
    d = _fake_request(sc, reqs, rid, "long job")
    p, out = _spawn(tmp_path, "P", 60)
    try:
        sc.common.write_json(d / "live.json", {"open": True, "pid": p.pid})
        # no tool running = a model call may be in flight: it only asks
        code, res = sc.worker_message({"session": SID, "text": "pause", "mode": "auto"})
        assert res["kind"] == "pause" and res["state"] == "pausing" and (d / "pause-request.json").exists()
        # the hub's observer sees the next tool start and freezes the worker there
        cp = sc.runctl.Checkpoint.load(rid)
        cp.observe(_assistant("m1", _tool("t1", "Bash", command="npm test")))
        cp.save()
        assert sc.runctl.Checkpoint.load(rid).safe_point()
        assert sc.runctl.pause_now(rid, by="checkpoint")
        time.sleep(0.4)
        n = len(_steps(out))
        time.sleep(0.6)
        assert len(_steps(out)) == n and p.poll() is None   # frozen, still alive
        assert sc.worker_payload(SID)["paused"] is True
        assert "**Paused**" in sc.worker_message({"session": SID, "text": "status", "mode": "auto"})[1]["answer"]
        code, res = sc.worker_message({"session": SID, "text": "continue", "mode": "auto"})
        assert res["kind"] == "resume" and res["ok"]
        time.sleep(0.6)
        assert len(_steps(out)) > n and _steps(out) == list(range(1, len(_steps(out)) + 1))  # same process, no restart
        assert not (d / "paused.json").exists()
    finally:
        p.kill()


@pytest.mark.skipif(not hasattr(signal, "SIGSTOP"), reason="pausing freezes the worker with SIGSTOP, which Windows lacks")
def test_cancel_stops_even_a_paused_worker(tmp_path, monkeypatch):
    sc = _sidecar()
    reqs = _wire_sidecar(sc, tmp_path, monkeypatch)
    rid = "20261210-150004-eeeeee"
    d = _fake_request(sc, reqs, rid, "long job")
    p, _ = _spawn(tmp_path, "C", 200)
    try:
        sc.common.write_json(d / "live.json", {"open": True, "pid": p.pid})
        assert sc.runctl.pause_now(rid, pid=p.pid)
        code, res = sc.worker_message({"session": SID, "text": "cancel", "mode": "auto"})
        assert res["kind"] == "cancel" and res["ok"]
        p.wait(8)
        assert (d / "stopped_by_user").exists() and not (d / "paused.json").exists()
    finally:
        if p.poll() is None:
            p.kill()


# ------------------------------------------------------------------------------------------ reconnect replay
def test_reconnect_replays_missed_updates_in_order_from_the_cursor(tmp_path, monkeypatch):
    sc = _sidecar()
    reqs = _wire_sidecar(sc, tmp_path, monkeypatch)
    rid = "20261210-150005-ffffff"
    _fake_request(sc, reqs, rid, "build the login page")
    for i in range(1, 6):
        sc.runctl.log_event(rid, "tool", f"step {i}")
    phone = sc.run_replay(SID, 0)
    assert phone["request_id"] == rid and phone["last_seq"] == 5
    cursor = phone["last_seq"]                                 # the phone saw 1..5, then lost signal
    for i in range(6, 10):
        sc.runctl.log_event(rid, "tool", f"step {i}")
    ag = sc.common.read_json(reqs / rid / "agents.json", {})
    ag["images"] = [{"id": "0123456789abcdef", "name": "login.png", "ext": "png"}]
    sc.common.write_json(reqs / rid / "agents.json", ag)
    laptop = _sidecar()                                        # another client, and a fresh helper process
    _wire_sidecar(laptop, tmp_path, monkeypatch)
    back = laptop.run_replay(SID, cursor)
    assert back["request_id"] == rid and back["status"] == "executing"   # the same run
    assert [e["text"] for e in back["events"]] == [f"step {i}" for i in range(6, 10)]
    assert [e["seq"] for e in back["events"]] == [6, 7, 8, 9]
    assert back["artifacts"][0]["name"] == "login.png"
    assert laptop.run_replay(SID, back["last_seq"])["events"] == []      # nothing replayed twice


# ------------------------------------------------------------------------------------------ crash recovery
def _interrupted(tmp_path, monkeypatch, *, provider="claude", session="sess-9"):
    """A Claude run killed mid-run: checkpoint says Edit done, Bash started, Read started; a steer unacked."""
    req = wire(tmp_path, monkeypatch)
    upd = importlib.import_module("command_centre.updates")
    (tmp_path / "state").mkdir()
    (tmp_path / "state" / "requests").symlink_to(req, target_is_directory=True)  # reaper reads STATE_DIR/requests
    monkeypatch.setattr(upd, "STATE_DIR", tmp_path / "state")
    monkeypatch.setattr(upd, "_workers_alive", lambda: False)
    monkeypatch.setattr(rc.common, "REQUESTS_DIR", req)
    r = request("ship the release notes", sid=SID)
    r["status"] = "executing"; r.save()
    run = cc.AgentRun(r.id, SID)
    run.start_main("Claude Code", "claude")
    run.save(force=True)                                     # the chat's index row, as a real run has
    cp = rc.Checkpoint(r.id)
    cp.data["provider"], cp.data["model"] = provider, "claude-opus-5-5"
    for ev in ({"type": "system", "subtype": "init", "session_id": session, "model": "claude-opus-5-5"},
               _assistant("m1", _tool("t1", "Edit", file_path="/notes.md")), _result("t1"),
               _assistant("m2", _tool("t2", "Bash", command="gh release create v1.2"), _tool("t3", "Read", file_path="/x"))):
        cp.observe(ev)
    if not session:
        cp.data["session_id"] = None
    cp.save()
    (r.dir / "inbox.jsonl").write_text(json.dumps({"id": "aa11bb22cc33", "text": "mention the bug fix", "mode": "queue"}) + "\n")
    (r.dir / "live.json").write_text(json.dumps({"open": True, "pid": 999999}))
    old = time.time() - 600
    for f in r.dir.iterdir():
        os.utime(f, (old, old))
    assert upd.reap_orphans() == [r.id]
    return st.Request(r.id), upd


def test_restart_mid_run_records_what_finished_what_is_uncertain_and_resumes_once(tmp_path, monkeypatch):
    r, upd = _interrupted(tmp_path, monkeypatch)
    rec = r["recovery"]
    assert r["status"] == "failed" and rec["resumable"] and rec["session_id"] == "sess-9"
    assert rec["done"] == ["Edit: /notes.md"]
    assert rec["uncertain"] == ["Bash: gh release create v1.2"]     # surfaced, never replayed blindly
    assert rec["safe_to_retry"] == ["Read: /x"]
    assert [m["text"] for m in rec["undelivered"]] == ["mention the bug fix"]
    # the chat sends the resume message; a second copy (two tabs, lost ack) starts nothing
    d1 = cc._route_turn(SID, f"Resume the interrupted run ({r.id})")
    d2 = cc._route_turn(SID, f"Resume the interrupted run ({r.id})")
    assert "cc_claude_execute" in d1 and "already resumed" in d2 and "Do not call any tools" in d2
    calls = []
    monkeypatch.setattr(cc, "run_claude", lambda prompt, **k: calls.append((prompt, k)) or
                        {"ok": True, "result": "Done. Note: resumed after a restart.", "session_id": "sess-9", "billing": "s"})
    monkeypatch.setattr(cc, "_limit_block", lambda *a, **k: None)
    out = json.loads(cc._tool_claude_execute({"request_id": r.id}))
    again = json.loads(cc._tool_claude_execute({"request_id": r.id}))
    # one run, no double charge: until the chat has shown the reply, asking again hands over the same one
    assert out["ok"] and len(calls) == 1 and again == out
    prompt, kw = calls[0]
    assert kw["resume_session"] == "sess-9"                  # the same session: finished model calls not redone
    assert "gh release create v1.2" in prompt and "may or may not have happened" in prompt
    assert "mention the bug fix" in prompt and "Do not redo steps that already finished" in prompt
    r2 = st.Request(r.id)
    assert r2["status"] == "done" and r2.id == r.id          # same run identity
    kinds = [e["kind"] for e in rc.events_after(r.id, 0)[0]]
    assert kinds.index("interrupted") < kinds.index("resuming") < kinds.index("done")


def test_retry_claim_resumes_resumable_runs_and_never_resends_uncertain_ones(tmp_path, monkeypatch):
    sc = _sidecar()
    r, upd = _interrupted(tmp_path, monkeypatch)
    monkeypatch.setattr(sc.common, "REQUESTS_DIR", tmp_path / "req")
    monkeypatch.setattr(sc.agents, "AGENTS_INDEX_DIR", tmp_path / "agents")
    monkeypatch.setattr(sc.updates, "INTERRUPTED", upd.INTERRUPTED)
    code, res = sc.retry_claim({"session": SID})
    assert res["ok"] and res["resume"] and res["message"] == f"Resume the interrupted run ({r.id})"
    assert sc.retry_claim({"session": SID})[1]["ok"] is False   # one tab, once


def test_codex_run_cut_off_shows_what_is_safe_instead_of_resending(tmp_path, monkeypatch):
    sc = _sidecar()
    r, upd = _interrupted(tmp_path, monkeypatch, provider="codex")
    assert not r["recovery"]["resumable"] and r["recovery"]["uncertain"]
    monkeypatch.setattr(sc.common, "REQUESTS_DIR", tmp_path / "req")
    monkeypatch.setattr(sc.agents, "AGENTS_INDEX_DIR", tmp_path / "agents")
    code, res = sc.retry_claim({"session": SID})
    assert res["ok"] is False and any("Uncertain" in ln for ln in res["recovery"]["lines"])
    assert any("Safe to retry" in ln for ln in res["recovery"]["lines"])
    out = cc._route_turn(SID, f"Resume the interrupted run ({r.id})")
    assert "not resumable" in out and "Do not call any tools" in out


# ------------------------------------------------------------------------------------------ messages stay visible
def _msgs(sc):
    return [(m["text"], m["state"]) for m in sc.session_messages(SID)]


def test_a_message_sent_mid_run_stays_on_record_and_is_never_taken_twice(tmp_path, monkeypatch):
    """A reload after sending: the chat reads the message back from here, with where it was sent."""
    sc = _sidecar(); reqs = _wire_sidecar(sc, tmp_path, monkeypatch)
    d = _fake_request(sc, reqs, "20261215-050000-aaaaaa", "build it")
    sc.common.write_json(d / "live.json", {"open": True, "pid": os.getpid()})
    body = {"session": SID, "text": "also the nav", "mode": "auto", "cid": "1765", "anchor": {"raw": "build it", "key": "Step 2", "at": 1}}
    _, first = sc.worker_message(body)
    _, again = sc.worker_message(body)  # the page reloaded before it heard back
    assert again["id"] == first["id"] and again["duplicate"]
    (m,) = sc.session_messages(SID)
    assert (m["text"], m["state"], m["cid"], m["anchor"]["key"]) == ("also the nav", "waiting", "1765", "Step 2")
    sc.runctl.ack_inbox(d.name, [m["id"]])
    assert _msgs(sc) == [("also the nav", "delivered")]
    sc.common.write_json(d / "live.json", {"open": False, "pid": os.getpid()})
    assert _msgs(sc) == [("also the nav", "delivered")]  # still shown once the run is over


def test_a_message_the_run_never_read_goes_back_to_one_queue(tmp_path, monkeypatch):
    sc = _sidecar(); reqs = _wire_sidecar(sc, tmp_path, monkeypatch)
    d = _fake_request(sc, reqs, "20261215-050000-bbbbbb", "build it", status="done")
    (d / "inbox.jsonl").write_text(json.dumps({"id": "abcabcabcabc", "text": "too late", "at": time.time() - 30}) + "\n", encoding="utf-8")
    sc.common.write_json(d / "live.json", {"open": False, "pid": 1})
    assert _msgs(sc) == [("too late", "missed")]
    claim = {"session": SID, "request": d.name, "id": "abcabcabcabc"}
    assert sc.worker_requeue(claim)[1] == {"ok": True, "text": "too late", "files": []}
    assert sc.worker_requeue(claim)[0] == 400 and _msgs(sc) == []  # the phone and the Mac can't both take it
    assert sc.runctl._inbox_unacked(d.name) == []


def test_a_message_caught_by_a_restart_waits_for_the_resume(tmp_path, monkeypatch):
    sc = _sidecar(); reqs = _wire_sidecar(sc, tmp_path, monkeypatch)
    d = _fake_request(sc, reqs, "20261215-050000-cccccc", "build it", status="failed")
    (d / "inbox.jsonl").write_text(json.dumps({"id": "abcabcabcabd", "text": "and this", "at": time.time() - 30}) + "\n", encoding="utf-8")
    req = sc.common.read_json(d / "request.json"); req["recovery"] = {"resumable": True}
    sc.common.write_json(d / "request.json", req)
    assert _msgs(sc) == [("and this", "waiting")]  # the resume prompt carries it: not queued as well
