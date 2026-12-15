"""hub_relay: the hub's stand-in at its usage limit (no model for work messages, Claude for the rest)."""
import json
import threading
import types
import urllib.error
import urllib.request
from importlib import import_module

import pytest
from cc_helpers import *  # noqa: F401,F403  (puts the plugin on the path as command_centre)

hr = import_module("command_centre.hub_relay")
RID = "20261215-161000-abc123"
NOTE = (f"fix the login\n\n[command-centre] Route: Claude Opus 5.5 (medium) — scoped\nrequest_id={RID}\n"
        f'ACTION: call cc_claude_execute(request_id="{RID}") now. Its only parameter is request_id. '
        "Reply starting with the line `Route: Claude Opus 5.5 (medium) — scoped`, then relay it.")
BRIDGE = [{"type": "function", "function": {"name": "tool_call"}}]
never = lambda m: pytest.fail("no model needed")  # noqa: E731


def ask(msgs, tools=BRIDGE, claude=never):
    return hr.answer({"messages": msgs, "tools": tools}, claude)


def test_a_work_message_becomes_its_tool_call():
    for content in (NOTE, [{"type": "text", "text": NOTE}]):
        fn = ask([{"role": "system", "content": "s"}, {"role": "user", "content": content}])["tool_calls"][0]["function"]
        assert fn["name"] == "tool_call"
        assert json.loads(fn["arguments"]) == {"calls": [{"name": "cc_claude_execute", "arguments": {"request_id": RID}}]}
    direct = [{"type": "function", "function": {"name": "cc_claude_execute"}}]
    fn = ask([{"role": "user", "content": NOTE}], direct)["tool_calls"][0]["function"]
    assert fn["name"] == "cc_claude_execute" and json.loads(fn["arguments"]) == {"request_id": RID}
    assert "tools aren't loaded" in ask([{"role": "user", "content": NOTE}], [])["content"]


def test_booleans_and_old_turns():
    note = f'[command-centre] x\nACTION: call cc_takeover(request_id="{RID}", accept=true) now'
    got = ask([{"role": "user", "content": NOTE}, {"role": "tool", "content": "{}"}, {"role": "user", "content": note}])
    call = json.loads(got["tool_calls"][0]["function"]["arguments"])["calls"][0]
    assert call == {"name": "cc_takeover", "arguments": {"request_id": RID, "accept": True}}


def test_the_result_is_shown_word_for_word():
    def after(res):
        return ask([{"role": "user", "content": NOTE}, {"role": "assistant", "content": None},
                    {"role": "tool", "content": res if isinstance(res, str) else json.dumps(res)}])["content"]
    reply = f"[[cc:reply {RID}:0f6cfa21]]"
    assert after({"request_id": RID, "ok": True, "route": "Route: X", "reply": reply, "note": "n"}) == f"Route: X\n\n{reply}"
    assert after({"results": [{"result": json.dumps({"request_id": RID, "ok": True, "reply": reply})}]}).endswith(reply)
    assert "Both are at their limits" in after({"request_id": RID, "ok": False, "usage_limit": "Both are at their limits"})
    assert after("[Tool execution cancelled]").startswith("Route: Claude Opus 5.5 (medium) — scoped\n\nProblem: [Tool")


def test_other_messages():
    assert ask([{"role": "user", "content": '[command-centre] Reply with exactly: "All caught up." Do not call any tools.'}]
               )["content"] == "All caught up."
    assert ask([{"role": "user", "content": "@tabbie hi"}], claude=lambda m: "Hello.")["content"] == "Hello."


def test_claude_answers_on_the_subscription_and_says_when_both_are_out(monkeypatch):
    gate, seen = hr.limits_gate, {}
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    monkeypatch.setattr(gate, "check", lambda a, *x, **k: gate.Gate(a, "ok"))

    def run(cmd, **k):
        seen.update(cmd=cmd, **k)
        return types.SimpleNamespace(returncode=0, stdout="Hi.\n", stderr="")
    assert hr.ask_claude([{"role": "system", "content": "SYS"}, {"role": "user", "content": "hello"}], run) == "Hi."
    assert seen["cmd"][seen["cmd"].index("--model") + 1] == "opus" and "ANTHROPIC_API_KEY" not in seen["env"]
    assert "hello" in seen["input"] and "SYS" not in seen["input"]
    monkeypatch.setattr(gate, "check", lambda a, *x, **k: gate.Gate(a, "blocked", message=f"{a} is full (resets 6pm)"))
    got = hr.ask_claude([{"role": "user", "content": "hello"}], lambda *a, **k: pytest.fail("must not run"))
    assert "claude is full" in got and "codex is full" in got


def test_http_needs_the_key_and_streams(monkeypatch, tmp_path):
    monkeypatch.setattr(hr, "KEY_FILE", tmp_path / "run" / "k")
    monkeypatch.setattr(hr, "log_decision", lambda **k: None)
    srv = hr.serve(port=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"

    def post(body, k):
        return urllib.request.urlopen(urllib.request.Request(base + "/v1/chat/completions", json.dumps(body).encode(),
                                                             {"Authorization": f"Bearer {k}"}), timeout=10).read().decode()
    body = {"messages": [{"role": "user", "content": NOTE}], "tools": BRIDGE}
    try:
        with pytest.raises(urllib.error.HTTPError) as e:
            post(body, "wrong")
        assert e.value.code == 401
        assert json.loads(post(body, hr.key()))["choices"][0]["finish_reason"] == "tool_calls"
        lines = [x for x in post({**body, "stream": True}, hr.key()).split("\n\n") if x]
        assert json.loads(lines[0][6:])["choices"][0]["delta"]["tool_calls"][0]["index"] == 0 and lines[-1] == "data: [DONE]"
    finally:
        srv.shutdown()
