"""A chat stays hooked up to its worker: when the turn showing a run is lost, Tabbie attaches a new one by
itself, and a message typed meanwhile joins that run instead of failing behind it."""
from __future__ import annotations
import json, os, threading, time

import pytest

from cc_helpers import ag, cc, prov, st, wire

re_ = cc.reattach


@pytest.fixture()
def chat(tmp_path, monkeypatch):
    wire(tmp_path, monkeypatch, {"executor": {"early_start": True}, "router": {"plan_threshold": 3}})
    monkeypatch.setattr(cc.runctl.common, "REQUESTS_DIR", tmp_path / "req")
    monkeypatch.setattr(cc, "STATE_DIR", tmp_path / "state")
    for name in ("_JOBS", "_UNSHOWN", "_PENDING"):
        monkeypatch.setattr(cc, name, {})
    monkeypatch.setitem(cc._RELAY, "on", True)
    proj = tmp_path / "proj"; proj.mkdir()
    monkeypatch.setattr(cc.projects, "registry_for", lambda *a, **k: None)
    monkeypatch.setattr(cc.projects, "resolve", lambda text, cwd: (str(proj), "workspace"))
    monkeypatch.setattr(cc.projects, "folders_for", lambda p: (p, []))
    monkeypatch.setattr(cc.projects, "expand_with_project", lambda sid, p, x: (p, x))
    monkeypatch.setattr(cc, "_session_cwd", lambda: str(proj))
    ran, go = [], threading.Event()

    def fake(r, feed=None, force=None):
        ran.append(r.id)
        r["status"] = "executing"; r.save()
        go.wait(10)
        r["status"] = "done"; r.save()
        return cc._relay(r, {"ok": True, "route": "Route: x"}, f"Finished {r['original_prompt']}")
    monkeypatch.setattr(cc, "_execute", fake)
    chat = type("Chat", (), dict(ran=ran, go=go, tmp=tmp_path))
    yield chat
    go.set()
    for j in list(cc._JOBS.values()):
        j["done"].wait(5)  # no run of this test finishes inside the next one


def rid_of(directive):
    return directive.split('request_id="')[1].split('"')[0]


def wait_for(fn, s=5):
    end = time.time() + s
    while not fn():
        assert time.time() < end, "timed out"
        time.sleep(0.02)


def lose_turn(rid):
    """The chat's turn attached to the run, then Hermes dropped it: its tool call is left waiting for nobody."""
    threading.Thread(target=cc._tool_claude_execute, args=({"request_id": rid},), daemon=True).start()
    wait_for(lambda: cc._JOBS[rid]["waiter"])


def open_worker(rid):
    """The run's Claude Code worker is taking messages; returns what it read."""
    d = st.Request(rid).dir
    (d / "live.json").write_text(json.dumps({"open": True, "pid": os.getpid(), "at": time.time()}))
    read = []

    def pump():
        for _ in range(200):
            for m in cc.runctl._jsonl(d / "inbox.jsonl"):
                if m["id"] not in [x["id"] for x in read]:
                    read.append(m); cc.runctl.ack_inbox(rid, [m["id"]])
            time.sleep(0.02)
    threading.Thread(target=pump, daemon=True).start()
    return read


def test_continue_hooks_back_up_to_the_running_job(chat):
    rid = rid_of(cc._route_turn("s1", "review the email box"))
    lose_turn(rid)
    d = cc._route_turn("s1", "continue")
    assert rid_of(d) == rid  # the same run, not a second one
    chat.go.set()
    out = json.loads(cc._tool_claude_execute({"request_id": rid}))
    shown = cc._on_transform_llm_output(response_text=out["reply"], session_id="s1")
    assert shown == "Finished review the email box" and chat.ran == [rid]
    assert cc._open_runs() == []


def test_message_goes_to_the_running_worker_and_its_reply_is_the_answer(chat):
    rid = rid_of(cc._route_turn("s1", "review the email box"))
    lose_turn(rid)
    read = open_worker(rid)
    assert rid_of(cc._route_turn("s1", "also check the sign-in page")) == rid
    assert [m["text"] for m in read] == ["also check the sign-in page"] and chat.ran == [rid]


def test_same_message_sent_again_is_not_passed_on_twice(chat):
    rid = rid_of(cc._route_turn("s1", "review the email box"))
    read = open_worker(rid)
    assert rid_of(cc._route_turn("s1", "review the email box")) == rid
    assert read == [] and chat.ran == [rid]


def test_stop_stops_the_earlier_job(chat, monkeypatch):
    rid = rid_of(cc._route_turn("s1", "review the email box"))
    killed = []
    monkeypatch.setattr(cc.procutil, "stop", lambda pid, **k: killed.append(pid))
    (st.Request(rid).dir / "live.json").write_text(json.dumps({"open": True, "pid": 4242}))
    assert rid_of(cc._route_turn("s1", "stop")) == rid
    assert killed == [4242] and (st.Request(rid).dir / prov.STOP_MARKER).exists()


def test_worker_that_cannot_take_messages_new_request_waits_its_turn(chat):
    rid = rid_of(cc._route_turn("s1", "review the email box"))  # e.g. Codex: no live input
    rid2 = rid_of(cc._route_turn("s1", "now fix the footer"))
    assert rid2 != rid and st.Request(rid2)["after"] == rid
    time.sleep(0.2)
    assert chat.ran == [rid]
    chat.go.set()
    out = json.loads(cc._tool_claude_execute({"request_id": rid2}))
    assert chat.ran == [rid, rid2]
    shown = cc._on_transform_llm_output(response_text=out["reply"], session_id="s1")
    assert "Finished now fix the footer" in shown and "Finished review the email box" in shown  # neither is lost


def test_other_chats_are_not_touched(chat):
    rid = rid_of(cc._route_turn("s1", "review the email box"))
    assert rid_of(cc._route_turn("s2", "continue")) != rid


class UI:
    def __init__(self):
        self.busy, self.started, self.result = False, [], "started"

    def active(self, sid):
        return self.busy

    def start(self, sid, rid):
        self.started.append((sid, rid))
        return self.result


def keeper(runs, ui):
    clock = [1000.0]
    k = re_.Keeper(runs, ui, now=lambda: clock[0])

    def after(s):
        for _ in range(int(s // 10)):
            clock[0] += 10
            k.tick()
    k.tick()
    return after


def test_reattaches_by_itself_and_shows_the_reply(chat):
    rid = rid_of(cc._route_turn("s1", "review the email box"))
    lose_turn(rid)
    ui = UI(); ui.busy = True
    after = keeper(cc._open_runs, ui)
    after(120)
    assert ui.started == []  # the turn is alive: hands off
    ui.busy = False
    after(40)
    assert ui.started == [("s1", rid)]  # nobody typed anything
    ui.busy = True
    chat.go.set()
    d = cc._route_turn("s1", re_.message(rid))
    out = json.loads(cc._tool_claude_execute({"request_id": rid_of(d)}))
    assert cc._on_transform_llm_output(response_text=out["reply"], session_id="s1") == "Finished review the email box"
    ui.busy = False
    after(3600)
    assert len(ui.started) == 1 and chat.ran == [rid]


def test_run_that_finished_while_detached_is_still_shown(chat):
    rid = rid_of(cc._route_turn("s1", "review the email box"))
    lose_turn(rid)
    chat.go.set()
    wait_for(lambda: rid not in cc._JOBS)
    ui = UI()
    keeper(cc._open_runs, ui)(40)
    assert ui.started == [("s1", rid)]
    out = json.loads(cc._tool_claude_execute({"request_id": rid}))
    assert out["reply"].startswith(f"[[cc:reply {rid}:") and chat.ran == [rid]  # shown, not run again


def test_hub_at_its_limit_backs_off_then_gives_up():
    ui = UI()
    after = keeper(lambda: [("s1", "r1")], ui)
    after(60); assert len(ui.started) == 1
    after(60); assert len(ui.started) == 2
    after(24 * 3600); assert len(ui.started) == len(re_.BACKOFF_S)


def test_deleted_chat_and_stopped_run_are_left_alone(chat):
    ui = UI(); ui.result = "gone"
    keeper(lambda: [("s1", "r1")], ui)(7200)
    assert len(ui.started) == 1
    rid = rid_of(cc._route_turn("s1", "review the email box"))
    cc._stop_worker(rid, "you")
    assert cc._open_runs() == []


def test_short_notice_counts_as_shown_once_the_hub_read_it(chat):
    cc._UNSHOWN["20261215-000000-aaaaaa"] = {"session_id": "s1", "result": {"usage_limit": "at its limit"}}
    cc._on_api_request(session_id="s1", api_call_count=1)
    assert cc._open_runs()
    cc._on_api_request(session_id="s1", api_call_count=2)
    assert cc._open_runs() == []


def test_waits_for_its_own_earlier_job_past_the_queue_limit(tmp_path, monkeypatch):
    """The reported bug: "this conversation is still running an earlier Claude job" after 30 minutes."""
    monkeypatch.setattr(prov, "LOCKS_DIR", tmp_path / "locks")
    got = threading.Event()

    def second():
        with prov.WorkerSlot(2, 0, "chat"):
            got.set()
    with prov.WorkerSlot(2, 0, "chat"):
        threading.Thread(target=second, daemon=True).start()
        assert not got.wait(1)
    assert got.wait(8)


def test_lost_reply_is_found_after_a_restart(tmp_path):
    req, ses = tmp_path / "req", tmp_path / "ses"
    ses.mkdir()
    rid = "20261215-030333-a8eb54"
    (req / rid).mkdir(parents=True)
    (req / rid / "request.json").write_text(json.dumps({"session_id": "chat1", "status": "done"}))
    (req / rid / "reply-0a1b2c3d.md").write_text("Reviewed: two findings fixed.\n")
    call = {"role": "assistant", "content": "", "tool_calls": [{"args": {"request_id": rid}}]}

    def found(*rows):
        (ses / "chat1.json").write_text(json.dumps({"messages": [call, *rows]}))
        return [x["token"] for x in re_.lost_replies(req, ses)]
    assert found({"role": "tool", "content": "[cancelled: session turn lease lost]"}) == ["0a1b2c3d"]
    assert found({"role": "tool", "content": json.dumps({"reply": f"[[cc:reply {rid}:0a1b2c3d]]"})}) == []
    assert found({"role": "assistant", "content": "Reviewed: two findings fixed."}) == []


def test_error_left_by_the_dropped_turn_is_reworded_in_place():
    s = type("S", (), {"messages": [{"role": "user", "content": "hi"}, {"role": "assistant", "_error": True,
             "content": "**No response from provider:**", "provider_details": "x"}]})()
    re_.soften_error(s, "stream")
    assert len(s.messages) == 2 and s.messages[1]["content"] == re_.PICKED_UP and s.messages[1]["_error"]
