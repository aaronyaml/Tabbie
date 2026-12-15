"""Every usable subscription is at its limit: the job waits in its chat and carries on by itself.

A run that can't go on anywhere used to end with "both are at their limits", and the user had to come back
and send it again. Now the same turn stays open: it says what it is waiting for, checks the limits again at
the first reset (and every few minutes, in case usage frees up early), then goes on with whichever agent is
free, the chat's own pick first. `limit_wait` in request.json is the durable record, so a Tabbie restart
picks the wait up again (unfinished()); Stop ends it.

`limit_progress` in request.json is what the stopped run leaves for the next one: its Claude session and
Codex thread ids, who ran last, and its last words (carry_on() turns that into the prompt).
"""
from __future__ import annotations

import os
import time
from pathlib import Path

from . import limits_gate
from .common import read_json
from .procutil import procutil

TICK_S = 3
RECHECK_S = 300       # usage can free up before the announced reset
LAG_S = 5             # ask just after the reset, not on the second
AFTER_S = 60          # the reset has passed and the account still says full: ask this often
UNKNOWN_S = 900       # no reset time given
KEEP_DAYS = 8         # longer than any weekly window

Candidate = tuple[str, str | None]  # ("claude" | "codex", model)


def look(candidates: list[Candidate], *, refresh: bool = True) -> tuple[Candidate | None, list]:
    """(the first candidate with usage left, every gate). Limits are always read fresh before a switch."""
    gates = []
    for agent, model in candidates:
        g = limits_gate.check(agent, model, purpose="work", refresh=refresh)
        if not g.blocked:
            return (agent, model), [*gates, g]
        gates.append(g)
    return None, gates


def line(gates: list, until: float, now: float) -> str:
    first = min(gates, key=lambda g: g.free_at or g.resets_at or now + UNKNOWN_S)
    who = limits_gate.LABEL.get(first.agent, first.agent)
    known = bool(first.free_at or first.resets_at)
    when = (f"{who} is back first, at {limits_gate.clock(until, now)}" if len(gates) > 1 else
            f"{who} is back at {limits_gate.clock(until, now)}") if known else \
        f"No reset time was given, so I'm checking every {RECHECK_S // 60} minutes"
    return f"Usage limit reached: {', and '.join(g.message for g in gates)}. {when}. I'm waiting and will carry on by myself."


def wait(candidates: list[Candidate], *, tell, stopped, save, sleep=time.sleep, now=time.time) -> Candidate | None:
    """Block until a candidate has usage left. None = the user stopped it. tell(line) whenever what it waits
    for changes; save({until, line}) keeps the durable record in step."""
    said = None
    while True:
        if stopped():
            return None
        free, gates = look(candidates)
        if free:
            return free
        t = now()
        until = min((g.free_at or g.resets_at or t + UNKNOWN_S) for g in gates)
        text = line(gates, until, t)
        key = [(g.agent, int((g.free_at or 0) // 120)) for g in gates]  # a few seconds' drift is not news
        if key != said:
            said = key
            tell(text)
        save({"until": until, "line": text})
        wake = min(t + RECHECK_S, until + LAG_S if until > t else t + AFTER_S)
        while now() < wake:
            if stopped():
                return None
            sleep(TICK_S)


def unfinished(requests_dir: Path, mine=lambda rid: False, now: float | None = None) -> list[str]:
    """Requests whose wait lost its process (a restart), oldest first."""
    now, out = now or time.time(), []
    for d in sorted(requests_dir.glob("*/request.json"))[-200:] if requests_dir.exists() else []:
        req = read_json(d, {}) or {}
        w = req.get("limit_wait")
        if not isinstance(w, dict) or req.get("status") != "executing" or mine(d.parent.name):
            continue
        pid = w.get("pid")
        if pid != os.getpid() and isinstance(pid, int) and procutil.alive(pid) and now - float(w.get("at") or 0) < 2 * RECHECK_S:
            continue  # another Tabbie process is still waiting on it
        out.append(d.parent.name)
    return out


def held(req: dict, now: float | None = None) -> bool:
    """A waiting request: no worker process, yet not an orphan."""
    w = req.get("limit_wait")
    return isinstance(w, dict) and (now or time.time()) - float(w.get("since") or 0) < KEEP_DAYS * 86400


def note_progress(data: dict, agent: str, res: dict) -> dict:
    """limit_progress after a run stopped on a limit."""
    p = dict(data.get("limit_progress") or {})
    sid = res.get("session_id") if agent == "claude" else res.get("thread_id")
    if sid:
        p[agent] = sid
    p["last"] = agent
    p["words"] = str(res.get("result") or "")[-4000:]
    return p


def carry_on(progress: dict, agent: str, *, transcript: str, repo: str) -> str:
    """What the next run must know. agent: who is about to run."""
    same = progress.get("last") == agent and progress.get(agent)
    parts = ["THIS REQUEST WAS ALREADY STARTED and stopped at a usage limit. Carry on from where it stopped.",
             "- Do not redo finished work: check the repo and files first.",
             "- A push, deploy, message or other action outside the project may already have happened: check before "
             "repeating it."]
    if same:
        parts.append("- This is the same session: everything above happened. The limit has reset.")
    else:
        parts.append("- Another agent did the latest part, described below. Treat its work as yours.")
        if transcript or progress.get("words"):
            parts += ["", "WHERE IT STOPPED:", transcript or progress["words"]]
        parts += ["", "REPO STATE:", repo]
    return "\n".join(parts)


def stop_result(rid: str) -> dict:
    return {"request_id": rid, "ok": False, "stopped": "stopped by you",
            "error": "stopped by you while it waited for a usage limit to reset",
            "note": "The user stopped this while it was waiting for a usage limit. Say so in one line; don't retry it."}

