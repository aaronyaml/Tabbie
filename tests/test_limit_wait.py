"""Everyone is at their limit: the job waits for the first reset and carries on (limit_wait.py)."""
from __future__ import annotations

import time
from datetime import datetime

import pytest

from test_early_start import cc, early, gate, request as make  # noqa: F401

lw = cc.limit_wait


def _gate(agent, until):
    return gate.Gate(agent, "blocked", 100.0, None, until, f"{agent} is out", free_at=until)


def test_reset_times_are_read_from_the_refusal():
    now = datetime(2026, 12, 15, 16, 0).timestamp()
    at = lambda *a: datetime(2026, 12, *a).timestamp()
    assert gate.parse_reset("try again at 6:42 PM.", now) == at(15, 18, 42)
    assert gate.parse_reset("resets 3pm", now) == at(16, 15, 0)
    assert gate.parse_reset("resets Dec 19 at 11am", now) == at(19, 11, 0)
    assert gate.parse_reset("try again in 2 hours 5 minutes", now) == now + 7500
    assert gate.parse_reset("SyntaxError", now) is None


def test_waits_for_the_first_reset_then_picks_that_agent(monkeypatch):
    clock, said, saved = [1000.0], [], []
    free_at = {"claude": 5000.0, "codex": 2000.0}
    monkeypatch.setattr(lw.limits_gate, "check", lambda a, m=None, **k: _gate(a, free_at[a]) if clock[0] < free_at[a]
                        else gate.Gate(a, "ok", 1.0, None, None, ""))
    got = lw.wait([("claude", "o"), ("codex", "s")], tell=said.append, stopped=lambda: False, save=saved.append,
                  sleep=lambda s: clock.__setitem__(0, clock[0] + s), now=lambda: clock[0])
    assert got == ("codex", "s") and 2000 <= clock[0] < 2020
    assert len(said) == 1 and "Codex is back first" in said[0] and saved[0]["until"] == 2000


def test_stop_ends_the_wait(monkeypatch):
    monkeypatch.setattr(lw.limits_gate, "check", lambda a, m=None, **k: _gate(a, time.time() + 900))
    assert lw.wait([("claude", None)], tell=lambda t: None, stopped=lambda: True, save=lambda d: None) is None


@pytest.mark.parametrize("back", ["claude", "codex"])
def test_job_stays_open_and_resumes_on_whoever_is_back(early, monkeypatch, back):
    cc.agents().save(["claude", "codex"], takeover=True)
    monkeypatch.setenv("TABBIE_LINKED", "claude,codex")
    monkeypatch.setitem(cc._WAIT, "on", True)
    out, ran, skew = {"claude", "codex"}, [], [0]
    monkeypatch.setattr(gate, "check", lambda a, m=None, **k: _gate(a, time.time() + 900) if a in out
                        else gate.Gate(a, "ok", 1.0, None, None, ""))

    def sleep(_s):
        r = cc.Request(rid)
        assert r["status"] == "executing" and lw.held(r.data)
        out.discard(back)
        skew[0] += 1000
    real = lw.wait
    monkeypatch.setattr(lw, "wait", lambda c, **k: real(c, **{**k, "sleep": sleep, "now": lambda: time.time() + skew[0]}))
    ok = {"ok": True, "result": "Done.", "billing": "sub", "model": "m"}
    monkeypatch.setattr(cc, "run_claude", lambda *a, **k: ran.append("claude") or dict(ok, session_id="c1"))
    monkeypatch.setattr(cc, "run_astra_executor", lambda *a, **k: ran.append("codex") or dict(ok, thread_id="t1"))
    r = make("fix it", project=early / "proj")
    rid = r.id
    res = cc._execute_or_wait(r)
    assert res.get("ok"), res
    assert ran[0] == back and not cc.Request(rid).data.get("limit_wait")


def test_a_restart_finds_the_waiting_job(early):
    r = make("fix it", project=early / "proj")
    r["status"], r["limit_wait"] = "executing", {"since": time.time(), "at": time.time(), "pid": 999999}
    r.save()
    assert r.id in lw.unfinished(cc.REQUESTS_DIR) and lw.unfinished(cc.REQUESTS_DIR, mine=lambda x: True) == []
